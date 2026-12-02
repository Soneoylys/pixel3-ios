# bkdm-relink

Turns a DyldExtractor (`dyldex`) extract of a plain-arm64 dyld-cache image back into a dylib dyld can load
outside the cache. Used for the iPhone 8's libBKDM1 (Touch ID sensor module, iOS 16.7 20H392), which the
iPhone X cache our phone runs lacks. biometrickitd `-module 1` dlopens it.

    DYLDEX=.../dyldex python3 tools/bkdm-relink/relink.py IN.dylib OUT.dylib CACHE A2S.json
    codesign -s - -f OUT.dylib

- ADRPs into the cache's shared GOT go to a new `__RLGOT` segment. That segment mirrors each used GOT page at
  the same page offset, so only the ADRP instructions change.
- Pointers into the image become rebases. Pointers into the cache become binds, named with
  `ipsw dyld a2s` (cached in A2S.json). Stub targets are named from the owning image's indirect table.
- ObjC: refs to classes that dyldex copied in become class binds. Method lists lose the cache's
  uniqued/relative flags. Class caches bind to `__objc_empty_cache`.
- Relative method lists become classic pointer lists (entsize 24) in `__RLGOT`. dyldex's selector pool in
  `__EXTRA_OBJC` is not an `__objc_selrefs` section, so libobjc never uniqued those names and every lookup by
  SEL missed (biometrickitd ran the superclass `init` and never opened AppleBiometricServices).
- `__objc_imageinfo`: version 0, OptimizedByDyld and bit 7 cleared, so libobjc does not treat the image as
  cache-preoptimised (it otherwise stores into the shared region).
- Layout: segments 16K-aligned relative to the image base. `__EXTRA_OBJC` is merged into `__DATA_DIRTY` (they
  share a page). The file is flat (fileoff = vmaddr - base) because dyld reads `__objc_imageinfo` at
  header + section address from the file mapping before it maps segments. That makes a 137 MB file (430 KB gzipped).
- `check.py OUT.dylib` checks each `__stubs` slot's bind against `otool -Iv`.
- Output: an `LC_DYLD_INFO_ONLY` with rebase, bind and export opcodes. The in-cache header flag is cleared.

Inputs and outputs are Apple binaries and stay in `work/` (gitignored).
