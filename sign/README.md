# TW220 的 Secure Boot 签名（MOK）

TW220 出厂锁 Secure Boot，`PK/KEK/db` 写在板载 SPI NOR 里，不能直接塞自己的证书。
唯一可行链是：**厂商签名的 shim（16.1）→ 自签 MOK 签名的 GRUB → 内核 / UKI**。
本目录放的就是这条链里"自己的那把钥匙"和已签好的 GRUB。

> 注意：Fedora 的 shim 在这台机器上不可用（mokmanager 签名不对，见
> `q8b/robo-kala-ntmer-tw220/README.md`），shim 必须用厂商给的那个。

## 1. 签名工具（已下载并安装）

装在 arm64 构建机（Debian 13）里，`.deb` 也留了一份在 `packages/` 可离线安装：

| 包 | 版本 | 提供的命令 |
|---|---|---|
| `sbsigntool` | 0.9.4-3.2+deb13u1 | `sbsign`、`sbverify`、`sbattach`、`sbvarsign`、`sbsiglist`、`sbkeysync` |
| `efitools` | 1.9.2-3.5 | `cert-to-efi-sig-list`、`sign-efi-sig-list`、`efi-readvar` |
| `mokutil` | 0.7.2-1 | `mokutil`（把 MOK.der 排进 enroll 队列） |
| `openssl` | 3.5.7 | 生成密钥/证书 |

安装脚本：`build-scripts/install-sign-tools.sh`（加 `--offline` 就走 `packages/` 里的 deb）。

## 2. 密钥（已生成）

`keys/` 下三个文件，一把 RSA-2048 自签证书：

| 文件 | 用途 | 说明 |
|---|---|---|
| `MOK.key` | `sbsign --key` | **私钥**，0600，这是这台机器的信任根，别外传/别进公共仓库 |
| `MOK.crt` | `sbsign --cert` | PEM 证书 |
| `MOK.der` | `mokutil --import` / MokManager 导入 | DER 格式 |

证书参数（shim 16.1 的要求都满足）：

- `CN=TW220 Secure Boot MOK, O=tw220, OU=boot`
- RSA-2048 + SHA-256，自签，有效期 **2026-11-10 → 2036-11-07**
- `extendedKeyUsage = codeSigning`，`basicConstraints = critical, CA:FALSE`，`keyUsage = critical, digitalSignature`

重新生成：`build-scripts/gen-mok-key.sh`（默认不覆盖已有 key，`FORCE=1` 才重建；**重建后必须重新 enroll**）。

## 3. 已签名的 GRUB

| 文件 | 规格 |
|---|---|
| `grub/out/grubaa64.efi`（原始） | 2,269,184 B，未签名 |
| `out/grubaa64.efi.signed` | **2,270,888 B**（多出 1,704 B 的 Authenticode 签名表） |
| SHA256 | `048edeb313adbaf49c854fe8637454b64224f9d5eb7e5697a37c6ab63a00e626` |

```
$ sbverify --cert keys/MOK.crt out/grubaa64.efi.signed
Signature verification OK
image signature issuers: - /CN=TW220 Secure Boot MOK/O=tw220/OU=boot
```

## 4. 上机部署顺序（TW220）

```
ESP/
├── grub.cfg                   # ← deploy/tw220-grub-menu.cfg（生效菜单，引导头 configfile 加载）
└── EFI/
    ├── BOOT/BOOTAA64.EFI        # 厂商签名的 shim 16.1（不是我们签的）
    └── tw220/
        ├── grubaa64.efi.signed  # ← 本目录产物
        └── MOK.der              # ← 本目录 keys/MOK.der
```

1. **dbupdate**：先把微软签名的 `dbupdate`（第三方 2023 CA）应用到 DB，否则 shim 本身起不来。
2. ESP 放上面这些文件；固件启动项指向 `\EFI\BOOT\BOOTAA64.EFI`（shim）。
3. 首次启动 shim 会提示无签名者 → 进 **MokManager**：`Enroll key from disk` → 选 `MOK.der` →
   `Continue` → `Yes` → `Reboot`。之后 shim 才认可我们签的 GRUB。
4. 已有 Linux 环境时可替代第 3 步：`mokutil --import MOK.der`（设一次性密码）→ 重启进 MokManager 确认。
5. GRUB 起来后由内嵌引导头加载 ESP `/grub.cfg`（源文件 `deploy/tw220-grub-menu.cfg`），菜单项完成 `devicetree` + `linux` / chainload。

**内核是否也要签**：取决于 shim 是否介入后续 `LoadImage`。稳妥做法是把
`kernel/out/Image` 也签一遍，或直接打成 UKI（kernel+dtb+initrd）再签，然后 GRUB 用
`chainloader` 或 systemd-boot 风格加载：

```bash
sbsign --key sign/keys/MOK.key --cert sign/keys/MOK.crt \
       --output kernel/out/Image.signed kernel/out/Image
```

## 5. 签名任意 EFI 载荷

```bash
bash ~/work/tw220/sign/build-scripts/sign-efi.sh <待签文件> [输出]
# 默认：~/work/tw220/grub/out/grubaa64.efi → sign/out/grubaa64.efi.signed
```

脚本会先打印签名前状态、签名、`sbverify` 校验、再写 `.sha256`。

## 6. 目录结构

```
sign/
├── README.md                       # 本文件
├── keys/                           # MOK.key(0600) / MOK.crt / MOK.der
├── out/grubaa64.efi.signed         # 已签名 GRUB（+ .sha256）
├── packages/                       # sbsigntool / efitools / mokutil 的 .deb
└── build-scripts/
    ├── install-sign-tools.sh       # apt 在线安装，或 --offline 用本地 deb
    ├── gen-mok-key.sh              # 生成 MOK.key/MOK.crt/MOK.der
    └── sign-efi.sh                 # sbsign + sbverify + sha256
```

## 7. 安全提醒

- `MOK.key` 是信任根：**丢了就要重新 enroll 一次**（MokManager 里删旧加新）；
  **泄露了任何拿到它的人都能给这台机器签任意 EFI 载荷**。不要放进 ESP、不要提交到公共仓库。
- 备份建议：`MOK.key` + `MOK.crt` 一起离线存（密码管理器/加密盘），别只留在工作目录。
- 换 key 后：重新签名 GRUB（以及内核/UKI），并重新 enroll 新 `MOK.der`，旧证书从 MOK 列表删掉。
