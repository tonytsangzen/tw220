// slone.efi — EL2 单入口加载器：由 GRUB chainload，一步把 Linux 启动到 EL2。
//
//   GRUB → chainload slone.efi
//     1) buffer 装载 slbounce.efi 驱动（装 EBS hook，常驻）
//     2) 从 BOOT 分区读内核 Image，buffer LoadImage + 补 device_handle + 设 cmdline
//     3) 读 EL2 dtb，InstallConfigurationTable(EFI_DTB_TABLE_GUID)（照 GRUB devicetree）
//     4) StartImage 内核 → efi-stub 调 ExitBootServices → hook 触发 Secure Launch → EL2
//
// 与 slboot.efi（只装驱动就返回 GRUB，需再手选 Linux EL2）的区别：本镜像把
// 「装驱动 + 载内核 + 装 dtb + 启动」合并成一次 chainload，菜单只需一项。
//
// 装载方式照抄 GRUB chainloader（本固件嵌套装载的坑，T4/T6 已证实）：
//   1) 源 buffer 用 AllocatePages(EfiLoaderCode)（页对齐、可执行），不是 AllocatePool；
//   2) LoadImage(SourceBuffer) 后固件不设 device_handle，必须手动补，否则
//      StartImage 返回 EFI_INVALID_PARAMETER。
//
// dtb 无需补 memory 节点：内核 EFI 启动时 efi-init.c reserve_regions() 会
// memblock_remove(0, PHYS_ADDR_MAX) 丢弃 DT memory 节点，纯用 EFI 内存图重建
// （T8 已用 memory size=0 的 EL2 dtb 经 GRUB 成功启动证实）。stub 只把 dtb 拷进
// 自己的缓冲并填 /chosen 的 linux,uefi-mmap-*，原样安装即可。
//
// 内核/dtb 在 BOOT 分区（fs-uuid B007-2026，挂载 /mnt/boot），与本镜像所在的
// ESP 不同卷 → 扫所有 SimpleFileSystem 句柄，按路径 Open 命中即读。
//
// 安全回退：驱动装载失败 → 不装 dtb 直接返回 GRUB；此后选正常 Linux，其
// devicetree 命令会把正常 dtb（zap-shader enabled）重装进配置表，hook 闸门
// 放行真实 EBS（EL1）。即便本镜像装了 EL2 dtb 后失败返回，正常 Linux 项的
// devicetree 也会覆盖配置表 → 仍 EL1。
//
// 标记：Tw220SL = stage<<8 | extra低8位（slone 专用段 0x40–0x49）
//   0x40 进入 / 0x41 读slbounce失败 / 0x42 LoadImage slbounce / 0x43 StartImage slbounce(0=常驻)
//   0x44 读内核失败 / 0x45 LoadImage内核 / 0x46 读dtb失败 / 0x47 装dtb配置表
//   0x48 StartImage内核返回(错误；正常不返回) / 0x49 即将StartImage内核(pre-launch)
#include <efi.h>
#include <efilib.h>

#define SLBOUNCE_PATH L"\\EFI\\tw220\\slbounce.efi"
/* EL2 专用内核（TZMEM SHM bridge 模式，无 QHEE 时 TZ 才收缓冲区）；EL1 菜单项仍用 \linux\Image。 */
#define KERNEL_PATH   L"\\linux\\Image-el2"
#define DTB_PATH      L"\\linux\\sc8280xp-ntmer-tw220-el2.dtb"
#define CMDLINE L"root=PARTUUID=12646726-27da-47c6-ab03-0a53ae1ede0c rw rootwait video=efifb:auto clk_ignore_unused pd_ignore_unused modprobe.blacklist=msm console=tty0 console=ttyAMA0,115200 consoleblank=0"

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

/* 从指定卷读文件到 AllocatePages 缓冲（页对齐）。memtype 由调用方定。 */
static EFI_STATUS read_from_vol(EFI_FILE_IO_INTERFACE *io, CHAR16 *path,
				EFI_MEMORY_TYPE memtype, VOID **buf, UINTN *size)
{
	EFI_FILE_HANDLE vol = NULL, file = NULL;
	EFI_FILE_INFO *info = NULL;
	UINTN infosz = SIZE_OF_EFI_FILE_INFO + 512;
	EFI_PHYSICAL_ADDRESS addr = 0;
	EFI_STATUS st;

	st = uefi_call_wrapper(io->OpenVolume, 2, io, &vol);
	if (EFI_ERROR(st))
		return st;
	st = uefi_call_wrapper(vol->Open, 5, vol, &file, path,
			       EFI_FILE_MODE_READ, 0);
	if (EFI_ERROR(st))
		return st;

	info = AllocatePool(infosz);
	if (!info) {
		uefi_call_wrapper(file->Close, 1, file);
		return EFI_OUT_OF_RESOURCES;
	}
	st = uefi_call_wrapper(file->GetInfo, 4, file, &GenericFileInfo,
			       &infosz, info);
	if (EFI_ERROR(st))
		goto out;

	*size = info->FileSize;
	UINTN pages = (*size + 4095) / 4096;
	st = uefi_call_wrapper(BS->AllocatePages, 4, AllocateAnyPages,
			       memtype, pages, &addr);
	if (EFI_ERROR(st))
		goto out;
	*buf = (VOID *)(UINTN)addr;
	st = uefi_call_wrapper(file->Read, 3, file, size, *buf);
out:
	FreePool(info);
	uefi_call_wrapper(file->Close, 1, file);
	return st;
}

/* 读本镜像所在 ESP 上的文件（slbounce 驱动）。 */
static EFI_STATUS read_file_self(EFI_HANDLE self, CHAR16 *path,
				 VOID **buf, UINTN *size)
{
	EFI_LOADED_IMAGE *li = NULL;
	EFI_FILE_IO_INTERFACE *io = NULL;
	EFI_STATUS st;

	st = uefi_call_wrapper(BS->HandleProtocol, 3, self,
			       &LoadedImageProtocol, (void **)&li);
	if (EFI_ERROR(st))
		return st;
	st = uefi_call_wrapper(BS->HandleProtocol, 3, li->DeviceHandle,
			       &FileSystemProtocol, (void **)&io);
	if (EFI_ERROR(st))
		return st;
	return read_from_vol(io, path, EfiLoaderCode, buf, size);
}

/* 扫所有 SimpleFileSystem 卷，按路径 Open 命中即读（内核/dtb 在 BOOT 分区）。
 * 命中卷的句柄经 *dev 返回，供内核补 device_handle / FileDevicePath。 */
static EFI_STATUS read_file_scan(CHAR16 *path, EFI_MEMORY_TYPE memtype,
				 VOID **buf, UINTN *size, EFI_HANDLE *dev)
{
	EFI_HANDLE *handles = NULL;
	UINTN n = 0, i;
	EFI_STATUS st, result = EFI_NOT_FOUND;

	st = uefi_call_wrapper(BS->LocateHandleBuffer, 5, ByProtocol,
			       &FileSystemProtocol, NULL, &n, &handles);
	if (EFI_ERROR(st))
		return st;

	for (i = 0; i < n; i++) {
		EFI_FILE_IO_INTERFACE *io = NULL;
		st = uefi_call_wrapper(BS->HandleProtocol, 3, handles[i],
				       &FileSystemProtocol, (void **)&io);
		if (EFI_ERROR(st))
			continue;
		st = read_from_vol(io, path, memtype, buf, size);
		if (!EFI_ERROR(st)) {
			*dev = handles[i];
			result = EFI_SUCCESS;
			break;
		}
	}
	FreePool(handles);
	return result;
}

/* GRUB 同款 buffer 装载 + 补 device_handle + StartImage。dev 为源文件所在卷。 */
static EFI_STATUS load_buffer(EFI_HANDLE self, EFI_HANDLE dev, CHAR16 *path,
			      VOID *buf, UINTN size, EFI_HANDLE *out_handle,
			      UINT8 mark_load, UINT8 mark_start)
{
	EFI_DEVICE_PATH *dp;
	EFI_LOADED_IMAGE *child_li = NULL;
	EFI_HANDLE handle = NULL;
	EFI_STATUS st;

	dp = FileDevicePath(dev, path);
	st = uefi_call_wrapper(BS->LoadImage, 6, FALSE, self, dp,
			       buf, size, &handle);
	Print(L"[slone] LoadImage %s: %r\n", path, st);
	mark(mark_load, st);
	FreePool(dp);
	if (EFI_ERROR(st))
		return st;

	st = uefi_call_wrapper(BS->HandleProtocol, 3, handle,
			       &LoadedImageProtocol, (void **)&child_li);
	if (!EFI_ERROR(st) && child_li)
		child_li->DeviceHandle = dev;

	if (out_handle)
		*out_handle = handle;

	st = uefi_call_wrapper(BS->StartImage, 3, handle, NULL, NULL);
	Print(L"[slone] StartImage %s: %r\n", path, st);
	mark(mark_start, st);
	return st;
}

EFI_STATUS efi_main(EFI_HANDLE ImageHandle, EFI_SYSTEM_TABLE *SystemTable)
{
	EFI_GUID dtb_guid = EFI_DTB_TABLE_GUID;
	EFI_LOADED_IMAGE *sli = NULL, *kli = NULL;
	EFI_HANDLE esp_dev = NULL, kdev = NULL, khandle = NULL;
	VOID *buf = NULL, *dtb = NULL;
	UINTN size = 0, dtbsz = 0;
	EFI_STATUS st;

	InitializeLib(ImageHandle, SystemTable);
	mark(0x40, read_currentel());
	Print(L"[slone] entered, CurrentEL=%d\n", (int)read_currentel());

	st = uefi_call_wrapper(BS->HandleProtocol, 3, ImageHandle,
			       &LoadedImageProtocol, (void **)&sli);
	if (EFI_ERROR(st) || !sli) {
		mark(0x41, st);
		return EFI_SUCCESS;
	}
	esp_dev = sli->DeviceHandle;

	/* 1) slbounce 驱动（ESP）：装 EBS hook，常驻。失败则不动配置表，回 GRUB。 */
	st = read_file_self(ImageHandle, SLBOUNCE_PATH, &buf, &size);
	if (EFI_ERROR(st)) {
		Print(L"[slone] read slbounce: %r\n", st);
		mark(0x41, st);
		return EFI_SUCCESS;
	}
	st = load_buffer(ImageHandle, esp_dev, SLBOUNCE_PATH, buf, size,
			 NULL, 0x42, 0x43);
	if (EFI_ERROR(st)) {
		Print(L"[slone] slbounce unavailable (%r); back to GRUB (EL1)\n", st);
		return EFI_SUCCESS;
	}
	Print(L"[slone] slbounce driver resident, EBS hook installed\n");

	/* 2) 内核 Image（BOOT 分区）：buffer LoadImage + 补 device_handle + cmdline。
	 *    先载内核再装 dtb，尽量缩短配置表持有 EL2 dtb 的窗口。 */
	st = read_file_scan(KERNEL_PATH, EfiLoaderCode, &buf, &size, &kdev);
	Print(L"[slone] read kernel: %r (%u bytes)\n", st, (UINT32)size);
	if (EFI_ERROR(st)) {
		mark(0x44, st);
		return EFI_SUCCESS;
	}
	{
		EFI_DEVICE_PATH *dp = FileDevicePath(kdev, KERNEL_PATH);
		st = uefi_call_wrapper(BS->LoadImage, 6, FALSE, ImageHandle, dp,
				       buf, size, &khandle);
		Print(L"[slone] LoadImage kernel: %r\n", st);
		mark(0x45, st);
		FreePool(dp);
		if (EFI_ERROR(st))
			return EFI_SUCCESS;
	}
	st = uefi_call_wrapper(BS->HandleProtocol, 3, khandle,
			       &LoadedImageProtocol, (void **)&kli);
	if (!EFI_ERROR(st) && kli) {
		kli->DeviceHandle = kdev;
		kli->LoadOptions = (VOID *)CMDLINE;
		kli->LoadOptionsSize = (StrLen(CMDLINE) + 1) * 2;
	}

	/* 3) EL2 dtb（BOOT 分区）：原样装进配置表（照 GRUB devicetree）。 */
	st = read_file_scan(DTB_PATH, EfiACPIReclaimMemory, &dtb, &dtbsz, &kdev);
	Print(L"[slone] read dtb: %r (%u bytes)\n", st, (UINT32)dtbsz);
	if (EFI_ERROR(st)) {
		mark(0x46, st);
		return EFI_SUCCESS;
	}
	st = uefi_call_wrapper(BS->InstallConfigurationTable, 2, &dtb_guid, dtb);
	Print(L"[slone] InstallConfigurationTable(dtb): %r\n", st);
	mark(0x47, st);
	if (EFI_ERROR(st))
		return EFI_SUCCESS;

	/* 4) StartImage 内核 → efi-stub EBS → hook SL → EL2。正常不返回。 */
	Print(L"[slone] launching kernel @ EL2 dtb\n");
	mark(0x49, 0);
	st = uefi_call_wrapper(BS->StartImage, 3, khandle, NULL, NULL);
	Print(L"[slone] StartImage kernel returned: %r\n", st);
	mark(0x48, st);
	return EFI_SUCCESS;
}