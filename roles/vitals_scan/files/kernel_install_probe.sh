#!/bin/sh
# LinuxVitals kernel-install state probe: inspect the artefacts of the latest
# installed kernel (initramfs, modules.dep, bootloader entry) and print a
# key=value block.
#
# Run by roles/vitals_scan/tasks/kernel_install_state.yml as `sh -c <this text>`
# with $1 set to ansible_facts['os_family']. Evaluated in
# kernel_install_facts.yml.
#
# Deliberately checks file sizes via stat(1), which only needs execute
# permission on the parent directory, not read permission on the file itself.
# Unreadable bootloader configs (grub.cfg, BLS drop-in directories, ESP) and
# unrecognised systemd-boot / unified kernel image layouts report `unknown`
# with a single-line reason= rather than firing falsely (#120).

os_family="${1:-}"

if stat -L -c '%s' /dev/null >/dev/null 2>&1; then
  stat_fmt="-c %s"
else
  stat_fmt="-f %z"
fi

# Resolve the latest installed kernel using the same rule as kernel.yml so
# both probes always inspect the same version.
list_installed_kernels() {
  for module_dir in /lib/modules/*; do
    [ -d "$module_dir" ] || continue
    version="${module_dir##*/}"
    if [ -f "$module_dir/modules.dep" ] ||
       [ -f "/boot/vmlinuz-$version" ] ||
       [ -f "/boot/vmlinuz-$version.efi" ] ||
       [ -f "/boot/kernel-$version" ]; then
      printf '%s\n' "$version"
    fi
  done
}

sanitize_kernel() {
  kernel_value="$1"
  for candidate in "$kernel_value" "/boot$kernel_value"; do
    if [ -L "$candidate" ]; then
      resolved_link="$(readlink -f "$candidate" 2>/dev/null || true)"
      if [ -n "$resolved_link" ]; then
        kernel_value="$resolved_link"
        break
      fi
    fi
  done
  kernel_value="${kernel_value##*/}"
  kernel_value="${kernel_value%.efi}"
  kernel_value="${kernel_value#vmlinuz-}"
  kernel_value="${kernel_value#vmlinux-}"
  kernel_value="${kernel_value#linux-}"
  kernel_value="${kernel_value#kernel-}"
  printf '%s' "$kernel_value"
}

reason=""
add_reason() {
  if [ -n "$1" ]; then
    reason="${reason:+$reason; }$1"
  fi
}

print_result() {
  clean_reason="$(printf '%s' "$reason" | tr '\n\r' '  ' | sed 's/[[:space:]]*$//')"
  printf 'kernel=%s\n' "$1"
  printf 'layout=%s\n' "$2"
  printf 'initramfs_status=%s\n' "$3"
  printf 'initramfs_path=%s\n' "$4"
  printf 'modules_dep_status=%s\n' "$5"
  printf 'bootloader_entry_status=%s\n' "$6"
  printf 'reason=%s\n' "$clean_reason"
}

# stat_path <path>: sets stat_outcome ("ok", "missing", or "unknown"),
# stat_size (when "ok"), and stat_err (when "unknown").
stat_path() {
  target="$1"
  parent="${target%/*}"
  [ -n "$parent" ] || parent="/"
  stat_size=""
  stat_err=""
  if [ -d "$parent" ] && [ ! -x "$parent" ]; then
    stat_outcome="unknown"
    stat_err="cannot access $parent: permission denied"
    return 0
  fi
  stat_rc=0
  # shellcheck disable=SC2086
  stat_out="$(LC_ALL=C stat -L $stat_fmt "$target" 2>&1)" || stat_rc=$?
  if [ "$stat_rc" -eq 0 ]; then
    stat_outcome="ok"
    stat_size="$stat_out"
    return 0
  fi
  case "$stat_out" in
    *"Permission denied"*|*"Operation not permitted"*)
      stat_outcome="unknown"
      stat_err="cannot stat $target: $stat_out"
      ;;
    *"No such file"*|*"Not a directory"*)
      stat_outcome="missing"
      ;;
    *)
      if [ ! -e "$target" ] && [ ! -L "$target" ] && [ -x "$parent" ]; then
        stat_outcome="missing"
      else
        stat_outcome="unknown"
        stat_err="cannot stat $target: $stat_out"
      fi
      ;;
  esac
}

latest="$(list_installed_kernels | sort -V | tail -n 1)"
if [ -z "$latest" ]; then
  latest="$(
    for module_dir in /lib/modules/*; do
      [ -d "$module_dir" ] || continue
      printf '%s\n' "${module_dir##*/}"
    done | sort -V | tail -n 1
  )"
fi

if [ -z "$latest" ]; then
  print_result "" "none" "not-checked" "" "not-checked" "not-checked"
  exit 0
fi

# 1. Check /lib/modules/<ver>/modules.dep
stat_path "/lib/modules/$latest/modules.dep"
case "$stat_outcome" in
  ok)
    modules_dep_status="present"
    ;;
  missing)
    modules_dep_status="missing"
    ;;
  *)
    modules_dep_status="unknown"
    add_reason "$stat_err"
    ;;
esac

# Helper for distro-default initramfs path in /boot
initramfs_status="unknown"
initramfs_path=""
check_distro_initramfs() {
  case "$os_family" in
    RedHat)
      initramfs_path="/boot/initramfs-$latest.img"
      ;;
    Debian)
      initramfs_path="/boot/initrd.img-$latest"
      ;;
    Suse)
      initramfs_path="/boot/initrd-$latest"
      ;;
    *)
      initramfs_path=""
      for candidate in "/boot/initramfs-$latest.img" "/boot/initrd.img-$latest" "/boot/initrd-$latest"; do
        if [ -e "$candidate" ] || [ -L "$candidate" ]; then
          initramfs_path="$candidate"
          break
        fi
      done
      if [ -z "$initramfs_path" ]; then
        if [ -d /boot ] && [ ! -x /boot ]; then
          initramfs_status="unknown"
          add_reason "cannot access /boot: permission denied"
        else
          initramfs_status="unknown"
          add_reason "unknown initramfs naming convention for OS family ${os_family:-unknown}"
        fi
        return 0
      fi
      ;;
  esac
  stat_path "$initramfs_path"
  case "$stat_outcome" in
    ok)
      if [ "$stat_size" -gt 0 ] 2>/dev/null; then
        initramfs_status="present"
      else
        initramfs_status="empty"
      fi
      ;;
    missing)
      initramfs_status="missing"
      ;;
    *)
      initramfs_status="unknown"
      add_reason "$stat_err"
      ;;
  esac
}

resolve_bls_asset() {
  rel="$1"
  base="$2"
  case "$rel" in
    /boot/*)
      if [ -e "$rel" ] || [ -L "$rel" ]; then
        printf '%s' "$rel"
        return 0
      fi
      ;;
  esac
  if [ -e "${base}${rel}" ] || [ -L "${base}${rel}" ]; then
    printf '%s' "${base}${rel}"
    return 0
  fi
  if [ "$base" != "/boot" ] && { [ -e "/boot${rel}" ] || [ -L "/boot${rel}" ]; }; then
    printf '%s' "/boot${rel}"
    return 0
  fi
  printf '%s' "${base}${rel}"
}

# 2. Inspect bootloader state (BLS entries, systemd-boot, UKI, GRUB)
has_loader_conf=0
for lc in /boot/loader/loader.conf /boot/efi/loader/loader.conf /efi/loader/loader.conf; do
  if [ -e "$lc" ]; then
    has_loader_conf=1
    break
  fi
done

has_bls=0
bls_found=0
bls_is_uki=0
bls_uki_path=""
bls_uki_root=""
bls_initrd_root=""
bls_initrds=""
bls_unreadable=""

for entries_dir in /boot/loader/entries /boot/efi/loader/entries /efi/loader/entries; do
  [ -d "$entries_dir" ] || continue
  if [ ! -r "$entries_dir" ] || [ ! -x "$entries_dir" ]; then
    bls_unreadable="${bls_unreadable:+$bls_unreadable; }cannot access $entries_dir: permission denied"
    continue
  fi
  has_bls=1
  for entry_conf in "$entries_dir"/*.conf; do
    [ -e "$entry_conf" ] || continue
    if [ ! -f "$entry_conf" ] && [ ! -L "$entry_conf" ]; then
      continue
    fi
    if [ ! -r "$entry_conf" ]; then
      bls_unreadable="${bls_unreadable:+$bls_unreadable; }cannot read $entry_conf: permission denied"
      continue
    fi
    bls_version="$(awk '$1 == "version" { print $2; exit }' "$entry_conf")"
    bls_linux="$(awk '$1 == "linux" { print $2; exit }' "$entry_conf")"
    bls_efi="$(awk '$1 == "efi" { print $2; exit }' "$entry_conf")"
    matched=0
    if [ "$bls_version" = "$latest" ]; then
      matched=1
    elif [ -n "$bls_linux" ]; then
      if [ "$(sanitize_kernel "$bls_linux")" = "$latest" ]; then
        matched=1
      else
        case "$bls_linux" in
          *"/$latest/"*|*"-$latest"|*"-$latest.efi")
            matched=1
            ;;
        esac
      fi
    elif [ -n "$bls_efi" ]; then
      case "$bls_efi" in
        *"/$latest.efi"|*"-$latest.efi"|*"-$latest-"*|*"/$latest/"*)
          matched=1
          ;;
      esac
    fi
    if [ "$matched" -eq 1 ]; then
      bls_found=1
      bls_root="${entries_dir%/loader/entries}"
      if [ -n "$bls_efi" ]; then
        bls_is_uki=1
        bls_uki_path="$bls_efi"
        bls_uki_root="$bls_root"
      else
        bls_initrd_root="$bls_root"
        bls_initrds="$(awk '$1 == "initrd" { print $2 }' "$entry_conf")"
      fi
      break
    fi
  done
  [ "$bls_found" -eq 1 ] && break
done

# Check GRUB configs if no BLS entry matched yet
has_grub=0
grub_found=0
grub_unreadable=""

for grub_dir in /boot/grub2 /boot/grub; do
  if [ -d "$grub_dir" ] && { [ ! -r "$grub_dir" ] || [ ! -x "$grub_dir" ]; }; then
    grub_unreadable="${grub_unreadable:+$grub_unreadable; }cannot access $grub_dir: permission denied"
  fi
done

if [ "$bls_found" -eq 0 ]; then
  for cfg in /boot/grub2/grub.cfg /boot/grub/grub.cfg /boot/efi/EFI/*/grub.cfg /efi/EFI/*/grub.cfg; do
    [ -e "$cfg" ] || continue
    if [ ! -f "$cfg" ] && [ ! -L "$cfg" ]; then
      continue
    fi
    if [ ! -r "$cfg" ]; then
      grub_unreadable="${grub_unreadable:+$grub_unreadable; }cannot read $cfg: permission denied"
      continue
    fi
    has_grub=1
    if awk -v target="$latest" '
      /^[[:space:]]*menuentry[[:space:]]/ { in_entry = 1; next }
      in_entry && /^[[:space:]]*\}[[:space:]]*$/ { in_entry = 0; next }
      in_entry && /^[[:space:]]*(linux|linuxefi|linux16)[[:space:]]+/ {
        p = $2
        sub(/^.*\//, "", p)
        sub(/\.efi$/, "", p)
        sub(/^(vmlinuz-|vmlinux-|linux-|kernel-)/, "", p)
        if (p == target) { found = 1; exit 0 }
      }
      END { exit(found ? 0 : 1) }
    ' "$cfg"; then
      grub_found=1
      break
    fi
  done
fi

# Check UKI directories and ESP access (needed if neither BLS nor GRUB found)
has_uki_files=0
uki_matched_file=""
uki_unreadable=""
esp_unreadable=""

for esp_dir in /boot/efi /efi; do
  if [ -d "$esp_dir" ] && { [ ! -r "$esp_dir" ] || [ ! -x "$esp_dir" ]; }; then
    esp_unreadable="${esp_unreadable:+$esp_unreadable; }cannot access $esp_dir: permission denied"
  fi
done

for uki_dir in /boot/efi/EFI/Linux /efi/EFI/Linux /boot/EFI/Linux; do
  [ -d "$uki_dir" ] || continue
  if [ ! -r "$uki_dir" ] || [ ! -x "$uki_dir" ]; then
    uki_unreadable="${uki_unreadable:+$uki_unreadable; }cannot access $uki_dir: permission denied"
    continue
  fi
  for uki_file in "$uki_dir"/*.efi; do
    [ -e "$uki_file" ] || continue
    has_uki_files=1
    case "${uki_file##*/}" in
      "$latest.efi"|*-"$latest.efi"|*-"$latest"-*.efi|"$latest"-*.efi)
        uki_matched_file="$uki_file"
        break
        ;;
    esac
  done
  [ -n "$uki_matched_file" ] && break
done

# 3. Evaluate layout, bootloader_entry_status, and initramfs_status
layout="unknown"
bootloader_entry_status="unknown"

if [ "$has_loader_conf" -eq 0 ] && { [ "$has_grub" -eq 1 ] || [ "$has_bls" -eq 1 ]; }; then
  esp_unreadable=""
fi

if [ "$bls_found" -eq 1 ] && [ "$bls_is_uki" -eq 1 ]; then
  layout="uki"
  bootloader_entry_status="present"
  uki_full="$(resolve_bls_asset "$bls_uki_path" "$bls_uki_root")"
  initramfs_path="$uki_full"
  stat_path "$uki_full"
  if [ "$stat_outcome" = "ok" ] && [ "$stat_size" -gt 0 ] 2>/dev/null; then
    initramfs_status="bundled"
  elif [ "$stat_outcome" = "unknown" ]; then
    initramfs_status="unknown"
    add_reason "$stat_err"
  else
    initramfs_status="unknown"
    add_reason "unified kernel image $uki_full could not be verified"
  fi
elif [ "$bls_found" -eq 1 ]; then
  if [ "$has_loader_conf" -eq 1 ] && [ "$has_grub" -eq 0 ]; then
    layout="systemd-boot"
  else
    layout="grub"
  fi
  bootloader_entry_status="present"
  if [ -n "$bls_initrds" ]; then
    old_ifs="$IFS"
    IFS='
'
    initrd_state="present"
    for rel_initrd in $bls_initrds; do
      [ -n "$rel_initrd" ] || continue
      resolved_initrd="$(resolve_bls_asset "$rel_initrd" "$bls_initrd_root")"
      initramfs_path="$resolved_initrd"
      stat_path "$resolved_initrd"
      case "$stat_outcome" in
        ok)
          if [ ! "$stat_size" -gt 0 ] 2>/dev/null; then
            initrd_state="empty"
            break
          fi
          ;;
        missing)
          initrd_state="missing"
          break
          ;;
        *)
          initrd_state="unknown"
          add_reason "$stat_err"
          break
          ;;
      esac
    done
    IFS="$old_ifs"
    initramfs_status="$initrd_state"
  elif [ "$layout" = "systemd-boot" ]; then
    initramfs_status="unknown"
    add_reason "systemd-boot entry for $latest specifies no initrd"
  else
    check_distro_initramfs
  fi
elif [ "$grub_found" -eq 1 ]; then
  layout="grub"
  bootloader_entry_status="present"
  check_distro_initramfs
elif [ -n "$uki_matched_file" ]; then
  layout="uki"
  initramfs_path="$uki_matched_file"
  stat_path "$uki_matched_file"
  if [ "$stat_outcome" = "ok" ] && [ "$stat_size" -gt 0 ] 2>/dev/null; then
    bootloader_entry_status="present"
    initramfs_status="bundled"
  elif [ "$stat_outcome" = "unknown" ]; then
    bootloader_entry_status="unknown"
    initramfs_status="unknown"
    add_reason "$stat_err"
  else
    bootloader_entry_status="unknown"
    initramfs_status="unknown"
    add_reason "unified kernel image $uki_matched_file could not be verified"
  fi
elif [ "$has_uki_files" -eq 1 ]; then
  layout="uki"
  bootloader_entry_status="unknown"
  initramfs_status="unknown"
  add_reason "unified kernel image layout detected; cannot match an image to $latest"
elif [ -n "$bls_unreadable" ] || [ -n "$grub_unreadable" ] || [ -n "$uki_unreadable" ] || [ -n "$esp_unreadable" ]; then
  if [ "$has_loader_conf" -eq 1 ]; then
    layout="systemd-boot"
  elif [ "$has_grub" -eq 1 ] || [ "$has_bls" -eq 1 ] || [ -n "$grub_unreadable" ] || [ -n "$bls_unreadable" ]; then
    layout="grub"
  else
    layout="unknown"
  fi
  bootloader_entry_status="unknown"
  [ -n "$bls_unreadable" ] && add_reason "$bls_unreadable"
  [ -n "$grub_unreadable" ] && add_reason "$grub_unreadable"
  [ -n "$uki_unreadable" ] && add_reason "$uki_unreadable"
  [ -n "$esp_unreadable" ] && add_reason "$esp_unreadable"
  if [ "$layout" != "systemd-boot" ]; then
    check_distro_initramfs
  else
    initramfs_status="unknown"
  fi
elif [ "$has_loader_conf" -eq 1 ]; then
  layout="systemd-boot"
  bootloader_entry_status="missing"
  initramfs_status="unknown"
  add_reason "systemd-boot entry for $latest not found, so initramfs path could not be checked"
elif [ "$has_bls" -eq 1 ] || [ "$has_grub" -eq 1 ]; then
  layout="grub"
  bootloader_entry_status="missing"
  check_distro_initramfs
else
  layout="unconfigured"
  bootloader_entry_status="unavailable"
  check_distro_initramfs
  if [ "$initramfs_status" = "missing" ] && [ ! -e "/boot/vmlinuz-$latest" ] && [ ! -e "/boot/vmlinuz-$latest.efi" ]; then
    initramfs_status="unknown"
  fi
  add_reason "no supported bootloader configuration found (GRUB, BLS, or systemd-boot)"
fi

print_result "$latest" "$layout" "$initramfs_status" "$initramfs_path" "$modules_dep_status" "$bootloader_entry_status"
