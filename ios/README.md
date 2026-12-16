# BoardCam (iPhone skeleton)

**Status: written, not yet compiled or run.** It was written in a cloud session with no Xcode, so expect a
few compile errors on first build. Fixing them on your Mac is the next step.

What it does now:
- full-screen camera with a square guide that turns **green when the phone points straight down** (under 8°),
  yellow under 20°, red beyond;
- shows the **distance to the table**: from LiDAR on phones that have it (iPhone 12 Pro and later Pro models,
  some iPads), otherwise from ARKit's detected table plane;
- **Snapshot**: saves the camera photo (`snap-*.jpg`), the LiDAR depth map (`snap-*-depth.f32`, raw 32-bit
  floats in metres) and the camera details (`snap-*.json`);
- **Record**: saves the camera stream as `game-*.mp4`.

Files appear in the **Files** app under *On My iPhone → BoardCam*. AirDrop or copy them to a computer, then run
the Python prototype on them:

```
cd vision
python3 -m boardvision snapshot snap-20261214-193000.jpg --annotate out.jpg
python3 -m boardvision video game-20261214-193000.mp4 --annotate out.mp4
```

Recordings must start with the pieces in the starting position (that is how the tracker learns what the
pieces look like).

## Before you build: macOS and Xcode (checked 16 Dec)

On macOS 13 Ventura the newest Xcode is 15.2, which can install apps only on iPhones running up to iOS 17.2,
so it cannot put this app on a current iPhone (SEEN: Apple's Xcode support table,
https://developer.apple.com/support/xcode/). Current Xcode 26 versions need macOS Sequoia 15.6 or Tahoe 26.2
and later. So the Mac needs a macOS upgrade before this app can be built for a current iPhone.

Until then, the real-board test does not need this app: record with the iPhone's own Camera app (see
docs/plan.md, "First real test") and run `vision/` on the video.

## Build it

Needs a Mac with Xcode that supports your iPhone's iOS version, a free Apple ID for signing, and a cable.
(Which Xcode needs which macOS: check Apple's Xcode page; your Mac's macOS version matters here.)

Option A, with XcodeGen:
```
brew install xcodegen
cd ios && xcodegen
open BoardCam.xcodeproj
```

Option B, by hand: in Xcode, File → New → Project → iOS App, name it BoardCam, interface SwiftUI. Delete the
generated ContentView and App files, drag in the three `.swift` files from `BoardCam/`, and in the target's
Info tab add *Privacy - Camera Usage Description* and set *Application supports iTunes file sharing* and
*Supports opening documents in place* to YES.

Then pick your iPhone as the run target, set your team under Signing, and press Run.

## Next steps (in order)
1. Make it compile and run; record a real game and a few snapshots.
2. Run the Python prototype on them and see what breaks on real pieces.
3. Move the board finding and square reading on to the phone (Core ML / Vision), so it follows the game live.
4. Use the LiDAR depth to find the board plane and corners, and piece heights (it may tell a pawn from a king).
