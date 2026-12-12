# TW220 Recovery EFI —— 菜单 + 加载恢复内核（LoadImage 路径，GRUB 同款）
#
# 与 ewokos Makefile 同构，但工具链用 VM 里的 aarch64-linux-gnu-gcc
# （-ffreestanding 裸机用法等价），并把 dtb（含 initrd 占位属性）以
# objcopy 二进制段链进来：deploy/out/sc8280xp-ntmer-tw220.dtb。
#
# 产物 BOOTAA64.EFI 交给 build-scripts/build-recovery-efi.sh 做 MOK 签名。

CC  = aarch64-linux-gnu-gcc
LD  = aarch64-linux-gnu-ld
OBJCOPY = aarch64-linux-gnu-objcopy

LOADER_ELF = boot.elf
LOADER_EFI = BOOTAA64.EFI

DTB = ../out/sc8280xp-ntmer-tw220.dtb

CFLAGS = -ffreestanding -fno-stack-protector -fno-stack-check \
	-fno-asynchronous-unwind-tables -fno-unwind-tables \
	-fPIE -fvisibility=hidden -mgeneral-regs-only -mstrict-align \
	-O2 -Wall -Wextra -I.

LDFLAGS = -T linker.ld -e efi_main

.PHONY: all clean

all: $(LOADER_EFI)

$(LOADER_EFI): $(LOADER_ELF) mkpefi.py
	python3 mkpefi.py $(LOADER_ELF) $(LOADER_EFI) 10

$(LOADER_ELF): main.o dtb.o linker.ld
	$(LD) main.o dtb.o $(LDFLAGS) -o $@

main.o: main.c efi.h
	$(CC) $(CFLAGS) -c $< -o $@

dtb.o: $(DTB)
	cp $< dtb.bin
	$(OBJCOPY) -I binary -O elf64-littleaarch64 -B aarch64 \
	    --rename-section .data=.rodata,alloc,load,readonly,data,contents \
	    dtb.bin $@

clean:
	rm -f main.o dtb.o dtb.bin $(LOADER_ELF) $(LOADER_EFI)
