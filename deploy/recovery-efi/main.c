/*
 * TW220 Recovery EFI —— 离线恢复分区上的菜单程序。
 *
 * 作用：从本分区读恢复内核（\EFI\REC\Image）+ initrd（\initrd.img），
 * 用户选模式后按 GRUB 的同款机制启动它们（LoadImage + LoadOptions +
 * StartImage；initrd 通过 FDT /chosen 的 linux,initrd-start/end 占位属性
 * 就地补丁传入——arm64 stub 不解析 mem-mapped 设备路径上的 initrd= 参数，
 * GRUB 也是走 FDT 属性）。重活（解压镜像、写 ext4、resize2fs）全部由
 * initramfs 里的 /bin/recovery-run 完成，本程序只负责菜单和加载。
 *
 * 复用 ewokos machines/qcom/8gen3/efi 的 efi.h 定义与文件读取机制；
 * 与 ewokos loader 不同：这里不 ExitBootServices（stub 自己做）、不用
 * 自定 bootinfo（走标准 EFI stub）、输出只走固件 ConOut 文本控制台。
 *
 * Secure Boot：本程序 MOK 签名。经 GRUB(→shim) chainload 进入时，shim
 * 的安全协议钩子在，LoadImage(MOK 签名内核) 放行——与 GRUB 的 linux 命令
 * 同一条链。固件 Boot From File 直启本程序仅在 SB 关闭时可用。
 */

#include "efi.h"

/* objcopy 以输入文件名生成符号：dtb.bin → _binary_dtb_bin_*（Makefile） */
extern const uint8_t _binary_dtb_bin_start[];
extern const uint8_t _binary_dtb_bin_end[];

static EFI_SYSTEM_TABLE* gST;
static EFI_BOOT_SERVICES* gBS;
static EFI_HANDLE gImage;
static EFI_LOADED_IMAGE_PROTOCOL* gImageInfo;

/* ---------------- 基础 ---------------- */

static uint64_t strlen_(const char* s) {
    uint64_t n = 0;
    while (s[n]) n++;
    return n;
}

static int str_eq_(const char* a, const char* b) {
    while (*a && *a == *b) { a++; b++; }
    return *a == *b;
}

static const char* str_str_(const char* hay, const char* needle) {
    if (!*needle) return hay;
    for (; *hay; hay++) {
        const char* h = hay;
        const char* n = needle;
        while (*h && *n && *h == *n) { h++; n++; }
        if (!*n) return hay;
    }
    return 0;
}

void* memcpy(void* d, const void* s, uint64_t n) {
    uint8_t* dd = (uint8_t*)d;
    const uint8_t* ss = (const uint8_t*)s;
    while (n--) *dd++ = *ss++;
    return d;
}

/* ---------------- ConOut 文本输出（ASCII → CHAR16） ---------------- */

static void con_puts(const char* ascii) {
    if (!gST || !gST->ConOut) return;
    CHAR16 w[512];
    uint64_t i = 0;
    for (; ascii[i] && i + 1 < sizeof(w) / sizeof(w[0]); i++)
        w[i] = (CHAR16)(uint8_t)ascii[i];
    w[i] = 0;
    gST->ConOut->OutputString(gST->ConOut, w);
}

static void con_hex(uint64_t v) {
    char buf[19];
    buf[0] = '0'; buf[1] = 'x';
    for (int i = 0; i < 16; i++) {
        uint8_t nib = (uint8_t)((v >> ((15 - i) * 4)) & 0xF);
        buf[2 + i] = nib < 10 ? (char)('0' + nib) : (char)('a' + nib - 10);
    }
    buf[18] = 0;
    con_puts(buf);
}

static void con_dec(uint64_t v) {
    char buf[24];
    int i = (int)sizeof(buf) - 1;
    buf[i] = 0;
    if (v == 0) buf[--i] = '0';
    while (v) { buf[--i] = (char)('0' + (v % 10)); v /= 10; }
    con_puts(buf + i);
}

static void con_mb(uint64_t bytes) {
    con_dec(bytes >> 20);
    con_puts(" MB");
}

/* ---------------- ConIn 按键 ---------------- */

static EFI_INPUT_KEY wait_key(void) {
    EFI_SIMPLE_TEXT_INPUT_PROTOCOL* in =
        (EFI_SIMPLE_TEXT_INPUT_PROTOCOL*)gST->ConIn;
    EFI_INPUT_KEY k;
    /* 先排干缓冲里积压的键（菜单选择误触） */
    while (!EFI_ERROR(in->ReadKeyStroke(in, &k)))
        ;
    BSFN_WaitForEvent wf = (BSFN_WaitForEvent)gBS->WaitForEvent;
    UINTN idx = 0;
    wf(1, &in->WaitForKey, &idx);
    in->ReadKeyStroke(in, &k);
    return k;
}

/* ---------------- 内存 ---------------- */

static EFI_PHYSICAL_ADDRESS alloc_pages_type(UINTN pages, uint32_t type) {
    EFI_PHYSICAL_ADDRESS p = 0;
    if (EFI_ERROR(gBS->AllocatePages(AllocateAnyPages, type, pages, &p)))
        return 0;
    return p;
}

/* ---------------- 从本卷读文件（ewokos read_file_sfs_handle 同款） ---------------- */

static void* read_own_file(const char* path, uint64_t* out_size) {
    static EFI_GUID sfs_guid = EFI_SIMPLE_FILE_SYSTEM_PROTOCOL_GUID;
    static EFI_GUID fi_guid = EFI_FILE_INFO_ID;
    CHAR16 wpath[256];
    uint64_t i = 0;
    for (; path[i] && i + 1 < sizeof(wpath) / sizeof(wpath[0]); i++)
        wpath[i] = (CHAR16)(uint8_t)path[i];
    wpath[i] = 0;

    if (!gImageInfo || !gImageInfo->DeviceHandle) {
        con_puts("[rec] no device handle\n");
        return 0;
    }
    EFI_SIMPLE_FILE_SYSTEM_PROTOCOL* sfs = 0;
    if (EFI_ERROR(gBS->HandleProtocol(gImageInfo->DeviceHandle,
                    (EFI_GUID*)&sfs_guid, (void**)&sfs)) || !sfs) {
        con_puts("[rec] volume has no SimpleFileSystem\n");
        return 0;
    }
    EFI_FILE_PROTOCOL* root = 0;
    if (EFI_ERROR(sfs->OpenVolume(sfs, (void**)&root)) || !root) {
        con_puts("[rec] OpenVolume failed\n");
        return 0;
    }
    EFI_FILE_PROTOCOL* f = 0;
    if (EFI_ERROR(root->Open(root, &f, wpath, EFI_FILE_MODE_READ, 0)) || !f) {
        con_puts("[rec] not found: ");
        con_puts(path);
        con_puts("\n");
        root->Close(root);
        return 0;
    }
    uint8_t info[256];
    UINTN info_size = sizeof(info);
    if (EFI_ERROR(f->GetInfo(f, (EFI_GUID*)&fi_guid, &info_size, info))) {
        f->Close(f);
        root->Close(root);
        return 0;
    }
    uint64_t fsize = ((EFI_FILE_INFO_HEAD*)info)->FileSize;

    UINTN pages = (fsize + EFI_PAGE_SIZE - 1) / EFI_PAGE_SIZE;
    EFI_PHYSICAL_ADDRESS buf = alloc_pages_type(pages, EfiLoaderData);
    UINTN rsz = fsize;
    EFI_STATUS st = f->Read(f, &rsz, (void*)(uintptr_t)buf);
    f->Close(f);
    root->Close(root);
    if (EFI_ERROR(st) || rsz != fsize) {
        con_puts("[rec] read failed: ");
        con_puts(path);
        con_puts("\n");
        return 0;
    }
    *out_size = fsize;
    return (void*)(uintptr_t)buf;
}

/* ---------------- FDT：/chosen 下 initrd 占位属性的就地补丁 ---------------- */

#define FDT_MAGIC 0xd00dfeed

static uint32_t be32_(const uint8_t* p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
           ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}

static void set_be64_(uint8_t* p, uint64_t v) {
    for (int i = 0; i < 8; i++)
        p[i] = (uint8_t)(v >> ((7 - i) * 8));
}

/*
 * 返回属性值（8 字节）在 FDT 缓冲内的偏移；找不到返回 -1。
 * 只做只读遍历 + 定位，不改结构块——initrd 属性在 DTS 里以
 * /bits/ 64 <0x0> 占位（见 sc8280xp-ntmer-tw220.dts /chosen），
 * 运行时同尺寸覆写即可，无需 fdt_open_into 那套重排。
 */
static long fdt_prop_value_offset(uint8_t* fdt, const char* prop_name) {
    if (be32_(fdt) != FDT_MAGIC) return -1;
    uint32_t totalsize = be32_(fdt + 4);
    uint32_t off_struct = be32_(fdt + 8);
    uint32_t off_strings = be32_(fdt + 12);
    if (off_struct >= totalsize || off_strings >= totalsize ||
        off_struct + 16 >= totalsize)
        return -1;
    const char* strings = (const char*)(fdt + off_strings);
    uint8_t* sp = fdt + off_struct;
    uint8_t* end = fdt + totalsize;
    long depth = -1;
    int in_chosen = 0;
    while (sp + 4 <= end) {
        uint32_t tok = be32_(sp);
        sp += 4;
        if (tok == 1) {                       /* FDT_BEGIN_NODE */
            depth++;
            const char* nm = (const char*)sp;
            uint64_t nl = strlen_(nm) + 1;
            if (depth == 1 && str_eq_(nm, "chosen"))
                in_chosen = 1;
            sp += nl;
            sp = (uint8_t*)(((uintptr_t)sp + 3) & ~(uintptr_t)3);
        } else if (tok == 2) {                /* FDT_END_NODE */
            if (depth == 1) in_chosen = 0;
            depth--;
            if (depth < 0) break;
        } else if (tok == 3) {                /* FDT_PROP */
            uint32_t len = be32_(sp);
            sp += 4;
            uint32_t noff = be32_(sp);
            sp += 4;
            const char* pn = strings + noff;
            if (in_chosen && depth == 1 && len == 8 &&
                    str_eq_(pn, prop_name))
                return (long)(sp - fdt);
            sp += ((len + 3) & ~(uint32_t)3);
        } else if (tok == 4) {                /* FDT_NOP */
            continue;
        } else if (tok == 9) {                /* FDT_END */
            break;
        } else {
            return -1;
        }
    }
    return -1;
}

/* ---------------- 启动恢复内核（GRUB loader/efi/linux.c 同款路径） ---------------- */

static void cmdline_for(uint64_t mode, char* out, uint64_t cap) {
    /* 与 GRUB Recovery 项同基线：tty0 + ttyAMA0 双保险、GOP 帧
     * 缓冲（simpledrm）、时钟/电源域不看管（本设备 late_initcall 黑屏
     * 坑的已验证解法）、initrd 逻辑全在 /init。 */
    static const char* common =
        "console=tty0 console=ttyAMA0,115200 video=efifb:auto "
        "loglevel=7 ignore_loglevel consoleblank=0 "
        "clk_ignore_unused pd_ignore_unused init=/init";
    const char* m = mode == 1 ? "recovery_mode=keephome"
                              : "recovery_mode=full";
    uint64_t i = 0;
    for (; common[i] && i + 1 < cap; i++) out[i] = common[i];
    out[i++] = ' ';
    for (uint64_t j = 0; m[j] && i + 1 < cap; j++) out[i++] = m[j];
    out[i] = 0;
}

static EFI_STATUS boot_recovery(uint64_t mode) {
    static const EFI_GUID li_guid = EFI_LOADED_IMAGE_PROTOCOL_GUID;
    static const EFI_GUID dtb_guid = EFI_DTB_TABLE_GUID;

    uint64_t ksize = 0, rsize = 0;
    con_puts("[rec] loading \\EFI\\REC\\Image ...\n");
    uint8_t* kbuf = (uint8_t*)read_own_file("\\EFI\\REC\\Image", &ksize);
    if (!kbuf || ksize < 64) {
        con_puts("[rec] FATAL: recovery kernel missing\n");
        return EFI_NOT_FOUND;
    }
    con_puts("[rec] loading \\initrd.img ...\n");
    uint8_t* rbuf = (uint8_t*)read_own_file("\\initrd.img", &rsize);
    if (!rbuf || rsize < 1024) {
        con_puts("[rec] FATAL: recovery initrd missing\n");
        return EFI_NOT_FOUND;
    }
    /* arm64 Image 头：0x38 处魔数 "ARM\x64"（booting.rst），防手滑文件 */
    if (be32_(kbuf + 0x38) != 0x644d5241u) {
        con_puts("[rec] FATAL: kernel Image magic bad\n");
        return EFI_INVALID_PARAMETER;
    }

    /* 内嵌 DTB 拷进 EfiBootServicesData 页（GRUB 装 FDT 同款内存类型），
     * 补丁 initrd 物理地址，装成 EFI config table。 */
    uint64_t dsize = (uint64_t)(_binary_dtb_bin_end - _binary_dtb_bin_start);
    UINTN dpages = (UINTN)((dsize + EFI_PAGE_SIZE - 1) / EFI_PAGE_SIZE);
    EFI_PHYSICAL_ADDRESS fdt_pa = alloc_pages_type(dpages, EfiBootServicesData);
    if (!fdt_pa) {
        con_puts("[rec] FATAL: dtb alloc failed\n");
        return EFI_OUT_OF_RESOURCES;
    }
    uint8_t* fdt = (uint8_t*)(uintptr_t)fdt_pa;
    memcpy(fdt, _binary_dtb_bin_start, dsize);

    long o1 = fdt_prop_value_offset(fdt, "linux,initrd-start");
    long o2 = fdt_prop_value_offset(fdt, "linux,initrd-end");
    if (o1 < 0 || o2 < 0) {
        con_puts("[rec] FATAL: dtb chosen initrd placeholders missing\n");
        return EFI_INVALID_PARAMETER;
    }
    set_be64_(fdt + o1, (uint64_t)(uintptr_t)rbuf);
    set_be64_(fdt + o2, (uint64_t)(uintptr_t)rbuf + rsize);

    con_puts("[rec] kernel ");
    con_mb(ksize);
    con_puts(" @");
    con_hex((uint64_t)(uintptr_t)kbuf);
    con_puts("  initrd ");
    con_mb(rsize);
    con_puts(" @");
    con_hex((uint64_t)(uintptr_t)rbuf);
    con_puts("  dtb ");
    con_dec(dsize);
    con_puts("\n");

    BSFN_InstallConfigurationTable ic =
        (BSFN_InstallConfigurationTable)gBS->InstallConfigurationTable;
    EFI_STATUS st = ic((EFI_GUID*)&dtb_guid, fdt);
    if (EFI_ERROR(st)) {
        con_puts("[rec] FATAL: InstallConfigurationTable(dtb) ");
        con_hex(st);
        con_puts("\n");
        return st;
    }

    /* LoadImage：内存映射设备路径指向内核缓冲（GRUB 同款）。经 shim 链
     * 进来时 shim 的安全钩子会验 MOK 签名；SB 关则直接放行。 */
    EFI_MEMMAP_DEVICE_PATH dp[2];
    dp[0].Header.Type = 1;                    /* HARDWARE device path */
    dp[0].Header.SubType = 3;                 /* Memory Mapped */
    dp[0].Header.Length = (uint16_t)sizeof(EFI_MEMMAP_DEVICE_PATH);
    dp[0].MemoryType = EfiLoaderData;
    dp[0].StartAddress = (uint64_t)(uintptr_t)kbuf;
    dp[0].EndAddress = (uint64_t)(uintptr_t)kbuf + ksize;
    dp[1].Header.Type = 0x7f;                 /* END */
    dp[1].Header.SubType = 0xff;              /* End Entire */
    dp[1].Header.Length = (uint16_t)sizeof(EFI_DEVICE_PATH_PROTOCOL);

    BSFN_LoadImage li = (BSFN_LoadImage)gBS->LoadImage;
    EFI_HANDLE h = 0;
    st = li(FALSE, gImage, (EFI_DEVICE_PATH_PROTOCOL*)dp, kbuf, (UINTN)ksize, &h);
    if (EFI_ERROR(st)) {
        con_puts("[rec] FATAL: LoadImage ");
        con_hex(st);
        if (st == EFI_SECURITY_VIOLATION) {
            con_puts(" (SECURITY VIOLATION: Secure Boot 下请走 GRUB 菜单的\n");
            con_puts("      RecoveryFS 项进入恢复；Boot From File 仅 SB 关闭时可用)");
        }
        con_puts("\n");
        return st;
    }

    EFI_LOADED_IMAGE_PROTOCOL* limg = 0;
    gBS->HandleProtocol(h, (EFI_GUID*)&li_guid, (void**)&limg);
    if (!limg) {
        con_puts("[rec] FATAL: no LoadedImage on kernel\n");
        return EFI_INVALID_PARAMETER;
    }
    char cmdline[512];
    cmdline_for(mode, cmdline, sizeof(cmdline));
    con_puts("[rec] cmdline: ");
    con_puts(cmdline);
    con_puts("\n[rec] booting kernel (若它正常接手本程序不再有输出)...\n\n");

    UINTN clen = strlen_(cmdline);
    UINTN wbytes = (clen + 1) * 2;
    void* wbuf = 0;
    if (EFI_ERROR(gBS->AllocatePool(EfiLoaderData, wbytes, &wbuf))) {
        con_puts("[rec] FATAL: cmdline alloc failed\n");
        return EFI_OUT_OF_RESOURCES;
    }
    CHAR16* w = (CHAR16*)wbuf;
    for (UINTN i = 0; i < clen; i++) w[i] = (CHAR16)(uint8_t)cmdline[i];
    w[clen] = 0;
    limg->LoadOptions = wbuf;
    limg->LoadOptionsSize = (UINTN)wbytes;

    BSFN_StartImage si = (BSFN_StartImage)gBS->StartImage;
    UINTN edsz = 0;
    CHAR16* ed = 0;
    st = si(h, &edsz, &ed);

    /* 到这里说明内核 stub 没接管成功（正常情况永不返回）。
     * EBS 已发生过，ConOut 输出属尽力而为。 */
    con_puts("\n[rec] kernel StartImage returned ");
    con_hex(st);
    con_puts("\n[rec] press any key to return ...\n");
    wait_key();
    return st;
}

/* ---------------- 菜单 ---------------- */

static void print_menu(void) {
    con_puts("\n");
    con_puts("==============================================\n");
    con_puts("  TW220 Offline Recovery\n");
    con_puts("==============================================\n");
    con_puts("  1) Restore rootfs + boot, KEEP /home\n");
    con_puts("  2) Restore rootfs + boot, FULL wipe\n");
    con_puts("  3) Exit (back to previous menu)\n");
    con_puts("----------------------------------------------\n");
    con_puts("  Restore OVERWRITES the LINUX and BOOT\n");
    con_puts("  partitions. Images: \\rootfs.img.gz \\boot.img.gz\n");
    con_puts("  Select [1/2/3]: ");
}

/* ---------------- 入口命令（GRUB 统一管理菜单） ----------------
 * GRUB 2.12+ 的 chainloader 把文件路径之后的参数放进被加载镜像的
 * LoadOptions（grub-core/loader/efi/chainloader.c:368），所以 GRUB 菜单项
 *   chainloader .../BOOTAA64.EFI keephome
 * 直接指定模式，本程序收到后跳过菜单直接执行。固件 Boot From File 单独
 * 启动时 LoadOptions 为空 → 退回内置菜单（3=Exit）。 */

static int mode_from_load_options(void) {
    if (!gImageInfo || !gImageInfo->LoadOptions || gImageInfo->LoadOptionsSize < 2)
        return 0;
    const CHAR16* w = (const CHAR16*)gImageInfo->LoadOptions;
    UINTN n = gImageInfo->LoadOptionsSize / 2;
    char ascii[256];
    UINTN i = 0;
    for (; i + 1 < n && i + 1 < sizeof(ascii); i++)
        ascii[i] = (char)(w[i] & 0xFF);
    ascii[i] = 0;
    con_puts("[rec] load options: ");
    con_puts(ascii);
    con_puts("\n");
    if (str_str_(ascii, "keephome")) return 1;
    if (str_str_(ascii, "full")) return 2;
    return 0;
}

/* ---------------- 入口 ---------------- */

uint64_t efi_main(EFI_HANDLE ImageHandle, EFI_SYSTEM_TABLE* SystemTable) {
    static const EFI_GUID li_guid = EFI_LOADED_IMAGE_PROTOCOL_GUID;

    gST = SystemTable;
    gBS = SystemTable->BootServices;
    gImage = ImageHandle;
    gBS->SetWatchdogTimer(0, 0, 0, 0);
    gBS->HandleProtocol(ImageHandle, (EFI_GUID*)&li_guid, (void**)&gImageInfo);

    con_puts("\n=== TW220 Recovery EFI ===\n");
    if (!gImageInfo || !gImageInfo->DeviceHandle) {
        con_puts("[rec] FATAL: no loaded-image device handle\n");
        return EFI_INVALID_PARAMETER;
    }

    /* GRUB 菜单统一管理模式：带命令直接执行，不带则退回内置菜单 */
    int pre = mode_from_load_options();
    if (pre == 1 || pre == 2) {
        con_puts(pre == 1
            ? "[rec] command: restore KEEP /home\n"
            : "[rec] command: restore FULL wipe\n");
        boot_recovery((uint64_t)pre);
        return 0;
    }

    for (;;) {
        print_menu();
        EFI_INPUT_KEY k = wait_key();
        if (k.UnicodeChar == '3') {
            con_puts("[rec] exit\n");
            return 0;
        }
        if (k.UnicodeChar == '1' || k.UnicodeChar == '2') {
            con_puts(k.UnicodeChar == '1'
                ? "\n[rec] mode: KEEP /home\n"
                : "\n[rec] mode: FULL wipe\n");
            boot_recovery(k.UnicodeChar == '1' ? 1 : 2);
        }
    }
}
