# SAdK-ServerConfig.exe: the players' setup tool. It embeds the shim (sadkmod's shim/wsock32.dll) and this
# repository's mods. SADKMOD is the path to a sadkmod checkout (the submodule).
#   make                     builds the shim and the mods (if needed) and embeds them
#   make SIGNED=<folder>     embeds the binaries of <folder> instead, laid out as bin/wsock32.dll and
#                            mods/<name>/mod.dll: the release workflow passes the signed ones (README.md, "Code
#                            signing policy"), so that what the tool installs is signed too; nothing is built then
CC = i686-w64-mingw32-gcc
SADKMOD ?= ../sadkmod
SADK_PRODUCT ?= sadklobby
include $(SADKMOD)/pch.mk
# the shim built for this tool carries this repository's product name and version
export SADK_PRODUCT SADK_VERSION
SHIM = $(SADKMOD)/shim/wsock32.dll
EMBED_MODS = billboards gamebridge assetshare
EMBED = build/embed/wsock32.dll $(EMBED_MODS:%=build/embed/%.dll)
MOD_INIS = $(foreach m,$(EMBED_MODS),../mods/$(m)/$(m).ini)

SAdK-ServerConfig.exe: main.c res.o
	$(CC) -O2 -s -mwindows -static-libgcc -o $@ main.c res.o -lcomctl32 -lshlwapi -lshell32 -lole32 -ladvapi32

res.o: serverconfig.rc resource.h serverconfig.manifest sadk.ico build/version.rc $(EMBED) $(MOD_INIS)
	$(WINDRES) -O coff -o $@ serverconfig.rc

# The version resource (publisher, product, version: Properties > Details), rewritten only when it changes.
build/version.rc: FORCE
	@python3 $(SADKMOD)/gen/version_rc.py $@ --product "$(SADK_PRODUCT)" --version "$(SADK_VERSION)" --exe \
		--file SAdK-ServerConfig.exe --description "SAdK-ServerConfig: sets up Die Siedler - Aufbruch der Kulturen for a revival lobby server"

# Staged in build/embed/, compared by content each time (a build with SIGNED and one without use the same names), so
# that the tool is linked again only when an embedded file changed.
ifeq ($(SIGNED),)
# The binaries as built here.
MODS = $(EMBED_MODS:%=../mods/build/%/mod.dll)

build/embed/wsock32.dll: $(SHIM) FORCE
	@mkdir -p $(dir $@)
	@cmp -s $< $@ || cp $< $@

build/embed/%.dll: ../mods/build/%/mod.dll FORCE
	@mkdir -p $(dir $@)
	@cmp -s $< $@ || cp $< $@

$(SHIM): FORCE
	$(MAKE) -C $(SADKMOD)/shim

$(MODS) &: FORCE
	$(MAKE) -C ../mods
else
# The binaries of $(SIGNED).
build/embed/wsock32.dll: FORCE
	@mkdir -p $(dir $@)
	@cmp -s $(SIGNED)/bin/wsock32.dll $@ || cp $(SIGNED)/bin/wsock32.dll $@

build/embed/%.dll: FORCE
	@mkdir -p $(dir $@)
	@cmp -s $(SIGNED)/mods/$*/mod.dll $@ || cp $(SIGNED)/mods/$*/mod.dll $@
endif

FORCE:
.PHONY: FORCE

clean:
	rm -rf SAdK-ServerConfig.exe res.o build
