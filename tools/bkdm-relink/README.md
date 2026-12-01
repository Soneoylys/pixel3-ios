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
- Output: an `LC_DYLD_INFO_ONLY` with rebase, bind and export opcodes. The in-cache header flag is cleared.

Inputs and outputs are Apple binaries and stay in `work/` (gitignored).
