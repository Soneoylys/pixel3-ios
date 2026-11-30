# screenprobe

Diagnostic dylib for PosterBoard, injected with `sweetenv=...;PosterBoard:DYLD_INSERT_LIBRARIES=/usr/lib/sp.dylib`
(repeat the whole blueapps set; boot-args hold 607 bytes). It logs through NSLog (`SCREENPROBE:`):

- `[UIScreen mainScreen]` bounds, `_referenceBounds`, scale (2 s after start, then every 30 s, 7 times);
- each `-[PBFHomeScreenPreviewImageBuilder homeScreenImageForConfiguration:...]` call: screen and imageScale;
- each zero-size `+[IOSurface bs_IOSurfaceWithWidth:height:options:]`, with its callers as image+offset.

`./build.sh` -> `out/screenprobe.dylib`; push it with `phonetest --push tools/apps/screenprobe/out/screenprobe.dylib:/usr/lib/sp.dylib:755`.
