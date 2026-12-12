// slboot.efi — 由 GRUB chainload，把 slbounce.efi 作为常驻 UEFI 驱动装好就返回 GRUB。
//
//   GRUB → chainload slboot.efi →（buffer 装载 slbounce 驱动，装 EBS hook）→ 返回 GRUB 菜单
//   → 选 Linux（EL2 dtb）→ 内核 efi-stub 调 ExitBootServices → hook 触发 Secure Launch → EL2
//
// 为什么驱动必须独立加载：GRUB chainloader 在 slboot 返回后会 UnloadImage(slboot)
// 释放其内存；hook 代码若住在 slboot 里会被释放→Linux 调 EBS 踩野指针。所以 hook
// 必须住在单独加载、常驻的 slbounce 驱动里（独立 image handle，不受 slboot 卸载影响）。
//
// 装载方式必须照抄 GRUB chainloader（本固件嵌套装载的坑，T4/T6 已证实）：
//   1) 源 buffer 用 AllocatePages(EfiLoaderCode)（页对齐、可执行），不是 AllocatePool；
//   2) LoadImage(SourceBuffer) 后固件不设 device_handle，必须手动补
//      loaded_image->device_handle = 父镜像的 DeviceHandle，否则 StartImage 返回
//      EFI_INVALID_PARAMETER。
//
// 标记：Tw220SL = stage<<8 | extra低8位
//   0x20 进入 / 0x21 读文件失败 / 0x22 LoadImage返回 / 0x23 StartImage返回(0=驱动装好)
#include <efi.h>
#include <efilib.h>

#define SLBOUNCE_PATH L"\\EFI\\tw220\\slbounce.efi"

static EFI_GUID sl_guid = { 0x7d3a91c0, 0x5b21, 0x4e8f,
	{ 0x9a, 0x66, 0x74, 0x77, 0x32, 0x32, 0x30, 0x02 } };

static void mark(UINT8 stage, UINT64 extra)
{
	UINT64 v = ((UINT64)stage << 8) | (extra & 0xff);
	uefi_call_wrapper(RT->SetVariable, 5, L"Tw220SL", &sl_guid,
			  EFI_VARIABLE_NON_VOLATILE |
			  EFI_VARIABLE_BOOTSERVICE_ACCESS |
			  EFI_VARIABLE_RUNTIME_ACCESS,
			  sizeof(v), &v);
}

static UINT64 read_currentel(void)
{
	UINT64 v;
	__asm__ volatile("mrs %0, CurrentEL" : "=r"(v));
	return (v >> 2) & 0x3;
}

/* 读文件到 AllocatePages(EfiLoaderCode) 缓冲（GRUB 同款，页对齐可执行） */
static EFI_STATUS read_file(EFI_HANDLE self, CHAR16 *path,
			    VOID **buf, UINTN *size)
{
	EFI_LOADED_IMAGE *li = NULL;
	EFI_FILE_IO_INTERFACE *io = NULL;
	EFI_FILE_HANDLE vol = NULL, file = NULL;
	EFI_FILE_INFO *info = NULL;
	UINTN infosz = SIZE_OF_EFI_FILE_INFO + 256;
	EFI_PHYSICAL_ADDRESS addr = 0;
	EFI_STATUS st;

	st = uefi_call_wrapper(BS->HandleProtocol, 3, self,
			       &LoadedImageProtocol, (void **)&li);
	if (EFI_ERROR(st))
		return st;
	st = uefi_call_wrapper(BS->HandleProtocol, 3, li->DeviceHandle,
			       &FileSystemProtocol, (void **)&io);
	if (EFI_ERROR(st))
		return st;
	st = uefi_call_wrapper(io->OpenVolume, 2, io, &vol);
	if (EFI_ERROR(st))
		return st;
	st = uefi_call_wrapper(vol->Open, 5, vol, &file, path,
			       EFI_FILE_MODE_READ, 0);
	if (EFI_ERROR(st))
		return st;

	info = AllocatePool(infosz);
	if (!info)
		return EFI_OUT_OF_RESOURCES;
	st = uefi_call_wrapper(file->GetInfo, 4, file, &GenericFileInfo,
			       &infosz, info);
	if (EFI_ERROR(st))
		goto out;

	*size = info->FileSize;
	UINTN pages = (*size + 4095) / 4096;
	st = uefi_call_wrapper(BS->AllocatePages, 4, AllocateAnyPages,
			       EfiLoaderCode, pages, &addr);
	if (EFI_ERROR(st))
		goto out;
	*buf = (VOID *)(UINTN)addr;
	st = uefi_call_wrapper(file->Read, 3, file, size, *buf);
out:
	FreePool(info);
	uefi_call_wrapper(file->Close, 1, file);
	return st;
}

static EFI_STATUS load_and_start(EFI_HANDLE self, CHAR16 *path)
{
	EFI_LOADED_IMAGE *li = NULL, *child_li = NULL;
	EFI_DEVICE_PATH *dp;
	EFI_HANDLE handle = NULL;
	VOID *buf = NULL;
	UINTN size = 0;
	EFI_STATUS status;

	status = read_file(self, path, &buf, &size);
	Print(L"[slboot] read %s: %r (%u bytes)\n", path, status, (UINT32)size);
	if (EFI_ERROR(status)) {
		mark(0x21, status);
		return status;
	}

	status = uefi_call_wrapper(BS->HandleProtocol, 3, self,
				   &LoadedImageProtocol, (void **)&li);
	if (EFI_ERROR(status)) {
		mark(0x21, status);
		return status;
	}
	dp = FileDevicePath(li->DeviceHandle, path);

	status = uefi_call_wrapper(BS->LoadImage, 6, FALSE, self, dp,
				   buf, size, &handle);
	Print(L"[slboot] LoadImage(buffer) %s: %r\n", path, status);
	mark(0x22, status);
	FreePool(dp);
	if (EFI_ERROR(status))
		return status;

	/* 关键：内存装载后固件不设 device_handle，照 GRUB 手动补上 */
	status = uefi_call_wrapper(BS->HandleProtocol, 3, handle,
				   &LoadedImageProtocol, (void **)&child_li);
	if (!EFI_ERROR(status) && child_li)
		child_li->DeviceHandle = li->DeviceHandle;

	status = uefi_call_wrapper(BS->StartImage, 3, handle, NULL, NULL);
	Print(L"[slboot] StartImage %s: %r\n", path, status);
	mark(0x23, status);
	return status;
}

EFI_STATUS efi_main(EFI_HANDLE ImageHandle, EFI_SYSTEM_TABLE *SystemTable)
{
	EFI_STATUS status;

	InitializeLib(ImageHandle, SystemTable);
	mark(0x20, read_currentel());
	Print(L"[slboot] entered, CurrentEL=%d\n", (int)read_currentel());

	status = load_and_start(ImageHandle, SLBOUNCE_PATH);
	if (EFI_ERROR(status))
		Print(L"[slboot] slbounce unavailable (%r); GRUB will boot EL1\n",
		      status);
	else
		Print(L"[slboot] slbounce driver resident, EBS hook installed\n");

	/* 返回 GRUB（已在运行）。驱动独立常驻，hook 留在 slbounce 内存里。
	 * 随后由 GRUB 正常菜单启动 Linux；EL2 dtb 才会触发 SL。 */
	Print(L"[slboot] returning to GRUB\n");
	return EFI_SUCCESS;
}