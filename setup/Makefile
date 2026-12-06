# SAdK-ServerConfig.exe: the players' setup tool. It embeds the shim (sadkmod's shim/wsock32.dll) and this
# repository's mods. SADKMOD is the path to a sadkmod checkout (the submodule).
CC = i686-w64-mingw32-gcc
SADKMOD ?= ../sadkmod
SADK_PRODUCT ?= sadklobby
include $(SADKMOD)/pch.mk
# the shim built for this tool carries this repository's product name and version
export SADK_PRODUCT SADK_VERSION
SHIM = $(SADKMOD)/shim/wsock32.dll

SAdK-ServerConfig.exe: main.c res.o
	$(CC) -O2 -s -mwindows -static-libgcc -o $@ main.c res.o -lcomctl32 -lshlwapi -lshell32 -lole32 -ladvapi32

MODS = ../mods/build/billboards/mod.dll ../mods/build/gamebridge/mod.dll ../mods/build/assetshare/mod.dll
MOD_INIS = ../mods/billboards/billboards.ini ../mods/gamebridge/gamebridge.ini ../mods/assetshare/assetshare.ini

# serverconfig.rc names the shim as build/wsock32.dll, wherever SADKMOD is
build/wsock32.dll: $(SHIM)
	@mkdir -p build
	cp $< $@

res.o: serverconfig.rc resource.h serverconfig.manifest sadk.ico build/version.rc build/wsock32.dll $(MODS) $(MOD_INIS)
	$(WINDRES) -O coff -o $@ serverconfig.rc

# The version resource (publisher, product, version: Properties > Details), rewritten only when it changes.
build/version.rc: FORCE
	@python3 $(SADKMOD)/gen/version_rc.py $@ --product "$(SADK_PRODUCT)" --version "$(SADK_VERSION)" --exe \
		--file SAdK-ServerConfig.exe --description "SAdK-ServerConfig: sets up Die Siedler - Aufbruch der Kulturen for a revival lobby server"

$(SHIM): FORCE
	$(MAKE) -C $(SADKMOD)/shim

$(MODS) &: FORCE
	$(MAKE) -C ../mods

FORCE:
.PHONY: FORCE

clean:
	rm -rf SAdK-ServerConfig.exe res.o build
