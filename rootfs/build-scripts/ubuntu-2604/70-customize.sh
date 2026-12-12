#!/bin/bash
# TW220 定制层 · 执行 customize.list（官方安装清单跑完之后）
#
# 两种模式：
#   chroot 模式（打包前，干净重建）：在 30-kernel-modules.sh 之后、40-package-rootfs.sh 之前
#     sudo bash 70-customize.sh                     # ROOT=/var/tmp/u2604
#  盘上模式（修已写好的 LINUX 分区）：在 62-kde-fallback.sh 之后
#     sudo bash 70-customize.sh /dev/sda4           # 挂到 MNT 上改，不动其它分区
#
# 换清单：CUSTOMIZE=/path/other.list bash 70-customize.sh ...
#
# 设计取舍：
#   - 只做"增量"，不改 10/20/25/30/60/61 里官方包集合，便于和官方清单对照
#   - 2026-11-16 起本清单同时承担"只留 GNOME"的清理（KDE/XFCE/lightdm/Xorg DDX 驱动）
#   - 所有 apt 调用都带 --no-install-recommends，与官方阶段保持一致（snapd/firefox 天然不进）
#   - purge 支持通配：先 dpkg-query 展开成真实包名，没匹配到就跳过而不是报错
#   - deburl 先在宿主缓存 .deb（/var/tmp/tw220-debs），重跑不重复下载
set -euo pipefail

HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
REPO_ROOT=$(CDPATH= cd -- "$HERE/../../.." && pwd)
MNT=${MNT:-/mnt/ubuntu-target}
DEBCACHE=${DEBCACHE:-/var/tmp/tw220-debs}
CUSTOMIZE=${CUSTOMIZE:-$HERE/customize.list}

DEV=""
DRY=0
for a in "$@"; do
  case "$a" in
    --dry-run) DRY=1 ;;
    *) DEV=$a ;;
  esac
done
MOUNTED=0
say() { printf '>> %s\n' "$*"; }
warn() { printf '  ! %s\n' "$*" >&2; }

[ -s "$CUSTOMIZE" ] || { echo "缺清单：$CUSTOMIZE" >&2; exit 1; }

if [ "$DRY" = 1 ]; then
  # 只验证清单语法与流程，不动任何东西（宿主上也能跑）
  ROOT=${ROOT:-/tmp/tw220-dryroot}
  mkdir -p "$ROOT/etc/apt/sources.list.d" "$ROOT/etc/fonts/conf.d"
  chroot() { printf '     [dry] chroot %s\n' "$*"; }
  install() { printf '     [dry] install %s\n' "$*"; }
  curl() { printf '     [dry] curl %s\n' "$*"; }
  mount() { :; }
  say "dry-run：只解析清单，不执行"
elif [ -n "$DEV" ]; then
  [ "$(id -u)" -eq 0 ] || { echo "需要 root（sudo）" >&2; exit 1; }
  say "盘上模式：挂载 $DEV → $MNT"
  mkdir -p "$MNT"
  mountpoint -q "$MNT" && umount "$MNT"
  mount "$DEV" "$MNT"
  ROOT=$MNT
  MOUNTED=1
  for m in dev dev/pts proc sys; do
    mkdir -p "$ROOT/$m"
    mountpoint -q "$ROOT/$m" || mount --bind "/$m" "$ROOT/$m"
  done
  rm -f "$ROOT/etc/resolv.conf"   # 悬空软链：先删再写，否则重定向 ENOENT
  printf 'nameserver 223.5.5.5\n' > "$ROOT/etc/resolv.conf"
else
  [ "$(id -u)" -eq 0 ] || { echo "需要 root（sudo）" >&2; exit 1; }
  ROOT=${ROOT:-/var/tmp/u2604}
  say "chroot 模式：$ROOT"
  [ -d "$ROOT/etc" ] || { echo "chroot 不存在：${ROOT}（先跑 00-chroot-env.sh）" >&2; exit 1; }
  for m in dev dev/pts proc sys; do
    mkdir -p "$ROOT/$m"
    mountpoint -q "$ROOT/$m" || mount --bind "/$m" "$ROOT/$m"
  done
fi

NEED_UPDATE=0
apt_in() { chroot "$ROOT" env DEBIAN_FRONTEND=noninteractive apt-get "$@"; }
ensure_index() {
  if [ "$NEED_UPDATE" = 1 ]; then
    say "apt update（清单里加了新源）"
    apt_in update -qq
    NEED_UPDATE=0
  fi
}

# purge 的通配展开（在 rootfs 里查，避免宿主 dpkg 库干扰）
expand_pkgs() {
  local p pat found
  EXPANDED=()
  if [ "$DRY" = 1 ]; then EXPANDED=("$@"); return; fi
  for pat in "$@"; do
    case "$pat" in
      *'*'*|*'?'*)
        found=$(chroot "$ROOT" dpkg-query -W -f='${Package}\n' "$pat" 2>/dev/null || true)
        if [ -z "$found" ]; then
          warn "无匹配：$pat"
        else
          while IFS= read -r p; do EXPANDED+=("$p"); done <<< "$found"
        fi
        ;;
      *)
        if chroot "$ROOT" dpkg-query -W -f='${Status}' "$pat" 2>/dev/null | grep -q 'install ok installed'; then
          EXPANDED+=("$pat")
        else
          warn "未安装：$pat"
        fi
        ;;
    esac
  done
}

font_decl() {  # kind, families...
  local kind=$1; shift
  case "$kind" in
    sans|serif|mono) ;;
    *) echo "font: 未知类别 ${kind}（只支持 sans/serif/mono）" >&2; exit 1 ;;
  esac
  eval "FONTS_$kind=(\"\$@\")"
}

say "清单：$CUSTOMIZE"
buf=""
while IFS= read -r raw || [ -n "$raw" ]; do
  line=${raw%%#*}
  # 续行：行尾是 \ 就和下一行拼起来（为了长包名列表好读）
  if [[ $line == *\\ ]]; then
    buf="$buf${line%\\} "
    continue
  fi
  line="$buf$line"
  buf=""
  [ -z "${line//[[:space:]]/}" ] && continue
  read -r -a argv <<< "$line"
  cmd=${argv[0]}
  args=("${argv[@]:1}")
  # 命令行原文（去掉第一个动作词），给 repo / font 这类"带空格参数"的动作用
  rest=$(printf '%s' "${line#"$cmd"}" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')

  case "$cmd" in
    note)
      say "note · ${args[*]}"
      ;;

    purge)
      ensure_index
      expand_pkgs "${args[@]}"
      if [ ${#EXPANDED[@]} -eq 0 ]; then
        say "purge：无匹配，跳过"
      else
        say "purge ${#EXPANDED[@]} 个：${EXPANDED[*]}"
        apt_in purge -y "${EXPANDED[@]}" >/dev/null
      fi
      ;;

    install)
      ensure_index
      say "install：${args[*]}"
      apt_in install -y --no-install-recommends "${args[@]}" >/dev/null
      ;;

    deburl)
      url=${args[0]:?deburl 需要 url}
      f="$DEBCACHE/$(basename "$url")"
      if [ "$DRY" = 1 ]; then
        say "[dry] 会下载并安装 $(basename "$url")"
        continue
      fi
      mkdir -p "$DEBCACHE"
      if [ ! -s "$f" ]; then
        say "下载 $(basename "$url")"
        curl -fL --retry 3 -o "$f.part" "$url"
        mv "$f.part" "$f"
      else
        say "复用缓存 $(basename "$f")（$(du -h "$f" | cut -f1)）"
      fi
      ensure_index
      cp "$f" "$ROOT/var/tmp/pkg.deb"
      say "安装 $(basename "$f")"
      apt_in install -y --no-install-recommends /var/tmp/pkg.deb >/dev/null
      rm -f "$ROOT/var/tmp/pkg.deb"
      ;;

    aptkey)
      name=${args[0]:?aptkey 需要 name}; kurl=${args[1]:?aptkey 需要 url}
      mkdir -p "$ROOT/etc/apt/keyrings"
      tmp="$DEBCACHE/key-$name"; mkdir -p "$DEBCACHE"
      curl -fL --retry 3 -o "$tmp" "$kurl"
      if ! chroot "$ROOT" command -v gpg >/dev/null 2>&1; then
        ensure_index; apt_in install -y --no-install-recommends gnupg >/dev/null
      fi
      cp "$tmp" "$ROOT/var/tmp/key.asc"
      chroot "$ROOT" gpg --batch --yes --dearmor -o "/etc/apt/keyrings/$name.gpg" /var/tmp/key.asc
      chmod 0644 "$ROOT/etc/apt/keyrings/$name.gpg"
      rm -f "$ROOT/var/tmp/key.asc"
      say "keyring：/etc/apt/keyrings/$name.gpg"
      ;;

    repo)
      name=${args[0]:?repo 需要 name}
      src=$rest
      src=${src#"$name"}
      src=$(printf '%s' "$src" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')
      # 允许清单里用引号包住整行，写文件时去掉
      case "$src" in
        \"*\") src=${src#\"}; src=${src%\"} ;;
        \'*\') src=${src#\'}; src=${src%\'} ;;
      esac
      mkdir -p "$ROOT/etc/apt/sources.list.d"
      printf '%s\n' "$src" > "$ROOT/etc/apt/sources.list.d/$name.list"
      say "源：$name.list → $src"
      NEED_UPDATE=1
      ;;

    file)
      src=${args[0]:?file 需要源路径}; dst=${args[1]:?file 需要目标路径}; mode=${args[2]:-0644}
      abssrc=$(CDPATH= cd -- "$REPO_ROOT/$(dirname -- "$src")" && pwd)/$(basename -- "$src")
      case "$abssrc" in "$REPO_ROOT"/*) ;; *) echo "file: 源必须在仓库内：$src" >&2; exit 1 ;; esac
      [ -f "$abssrc" ] || { echo "file: 不存在：$src" >&2; exit 1; }
      [ -d "$ROOT/$dst" ] && dst="$dst/$(basename -- "$abssrc")"
      mkdir -p "$ROOT/$(dirname -- "$dst")"
      install -m "$mode" -o root -g root "$abssrc" "$ROOT/$dst"
      say "file：$src → $dst ($mode)"
      ;;

    enable)
      for u in "${args[@]}"; do
        if chroot "$ROOT" systemctl enable "$u" >/dev/null 2>&1; then
          say "enable：$u"
        else
          warn "$u enable 失败（单元不存在？）"
        fi
      done
      ;;

    font)
      # 字形名带空格，所以 font 行用 '|' 分隔：font sans Inter | Noto Sans CJK SC | DejaVu Sans
      IFS='|' read -r -a parts <<< "$rest"
      kind=$(printf '%s' "${parts[0]:-}" | xargs)
      fams=()
      for p in "${parts[@]:1}"; do
        p=$(printf '%s' "$p" | xargs)
        [ -n "$p" ] && fams+=("$p")
      done
      font_decl "$kind" "${fams[@]}"
      ;;

    disable)
      for u in "${args[@]}"; do
        if [ "$DRY" = 1 ]; then say "[dry] disable $u"; continue; fi
        chroot "$ROOT" systemctl disable "$u" >/dev/null 2>&1 && say "disable：$u" || warn "$u disable 失败（单元不存在？）"
      done
      ;;

    session)
      name=${args[0]:?session 需要 会话名或 '-'}
      sUser=${TW220_USER:-tw220}
      sFile="$ROOT/var/lib/AccountsService/users/$sUser"
      if [ "$DRY" = 1 ]; then say "[dry] session=${name}（${sFile}）"; continue; fi
      if [ "$name" = "-" ]; then
        rm -f "$sFile"
        say "session：删掉 $sUser 的会话记录（gdm 用默认会话）"
      else
        mkdir -p "$(dirname "$sFile")"
        {
          echo '[User]'
          echo 'Language='
          echo "XSession=$name"
          echo 'SystemAccount=false'
        } > "$sFile"
        chmod 600 "$sFile"
        say "session：$sUser → $name"
      fi
      ;;

    writeenv)
      [ ${#args[@]} -ge 1 ] || { echo "writeenv 需要至少一个 KEY=VALUE" >&2; exit 1; }
      if [ "$DRY" = 1 ]; then say "[dry] writeenv ${args[*]}"; continue; fi
      mkdir -p "$ROOT/etc"
      printf '%s\n' "${args[@]}" > "$ROOT/etc/environment"
      chmod 644 "$ROOT/etc/environment"
      say "writeenv：${args[*]}"
      ;;

    rm)
      for p in "${args[@]}"; do
        case "$p" in
          /*) ;;
          *) echo "rm: 需要绝对路径：$p" >&2; exit 1 ;;
        esac
        case "$p" in
          *..*) echo "rm: 路径不能含 ..：$p" >&2; exit 1 ;;
        esac
        if [ "$DRY" = 1 ]; then say "[dry] rm -rf $p"; continue; fi
        if [ -e "$ROOT$p" ] || [ -L "$ROOT$p" ]; then
          rm -rf "$ROOT$p"
          say "rm：$p"
        else
          warn "不存在：$p"
        fi
      done
      ;;

    autoremove)
      ensure_index
      say "autoremove（清理 purge 后的孤儿）"
      apt_in autoremove -y --purge >/dev/null
      ;;

    *)
      echo "未知动作：${cmd}（见 customize.list 头部语法）" >&2
      exit 1
      ;;
  esac
done < "$CUSTOMIZE"

# ── 字体别名落地 ──
if [ -n "${FONTS_sans[*]:-}${FONTS_serif[*]:-}${FONTS_mono[*]:-}" ]; then
  conf="$ROOT/etc/fonts/conf.d/45-tw220-fonts.conf"
  mkdir -p "$(dirname "$conf")"
  {
    echo '<?xml version="1.0"?>'
    echo '<!DOCTYPE fontconfig SYSTEM "fonts.dtd">'
    echo '<!-- 由 rootfs/build-scripts/ubuntu-2604/70-customize.sh 按 customize.list 生成 -->'
    echo '<fontconfig>'
    for kind in sans serif mono; do
      eval "fams=(\"\${FONTS_$kind[@]:-}\")"
      [ ${#fams[@]} -gt 0 ] || continue
      case "$kind" in
        sans) generic=sans-serif ;;
        serif) generic=serif ;;
        mono) generic=monospace ;;
      esac
      echo "  <alias><family>${generic}</family><prefer>"
      for f in "${fams[@]}"; do echo "    <family>$f</family>"; done
      echo "  </prefer></alias>"
    done
    # 硬写 Ubuntu 字体的匹配改写到首选家族（GNOME/Qt 默认值里都写死过）
    for pair in "Ubuntu:${FONTS_sans[0]:-}" "Cantarell:${FONTS_sans[0]:-}" "Ubuntu Mono:${FONTS_mono[0]:-}"; do
      from=${pair%%:*}; to=${pair#*:}
      [ -n "$to" ] || continue
      printf '  <match target="pattern"><test qual="any" name="family"><string>%s</string></test><edit name="family" mode="assign" binding="strong"><string>%s</string></edit></match>\n' "$from" "$to"
    done
    echo '</fontconfig>'
  } > "$conf"
  say "fontconfig：$conf"
  chroot "$ROOT" fc-cache -f >/dev/null 2>&1 || warn "fc-cache 未执行（fontconfig 未装？）"
fi

if [ "$DRY" = 1 ]; then
  say "CUSTOMIZE_OK (dry-run，未执行任何安装/卸载)"
  exit 0
fi

if [ "$MOUNTED" = 1 ]; then
  say "卸载 $MNT"
  for m in dev/pts dev proc sys; do
    mountpoint -q "$ROOT/$m" 2>/dev/null && umount -l "$ROOT/$m" || true
  done
  umount "$MNT" || warn "umount $MNT 失败（有进程占用？）"
fi

say "包数：$(chroot "$ROOT" dpkg -l 2>/dev/null | grep -c '^ii' || echo '?')"
say "CUSTOMIZE_OK"
