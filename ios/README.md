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

## Setting up the Mac and iPhone (D87, 16 Dec: going for LiDAR)

Checked 16 Dec (SEEN, Apple's pages): the MacBook Air (M1, 2020) can run macOS 27 Golden Gate
(https://support.apple.com/127255), and the newest Xcode (27.3) needs macOS Tahoe 26.6 or later
(https://developer.apple.com/xcode/system-requirements). macOS 13, on the Mac now, cannot build for a current
iPhone. Nothing here costs money; a free Apple ID is enough to put the app on your own iPhone.

1. **Update macOS:** Apple menu, System Settings, General, Software Update; choose macOS 27. Back up first.
   It is a large download and takes about an hour.
2. **Install Xcode** from the Mac App Store (free, large). Open it once and let it install its parts.
3. **Sign in to Xcode** with your Apple ID: Xcode, Settings, Accounts, +. (This uses your existing Apple ID; no
   paid developer account is needed for your own phone. An app signed this way runs for 7 days, then you press
   Run again: UNVERIFIED for the current Xcode.)
4. **iPhone Developer Mode:** plug the iPhone into the Mac; on the iPhone, Settings, Privacy and Security,
   Developer Mode, on (it restarts).
5. **Make the Xcode project**, either way:
   - Homebrew and XcodeGen: `brew install xcodegen`, then `cd ios && xcodegen && open BoardCam.xcodeproj`.
   - By hand: File, New, Project, iOS App, name BoardCam, SwiftUI. Delete the generated ContentView and App
     files, drag in the four `.swift` files from `BoardCam/`, and in the target's Info tab add
     *Privacy - Camera Usage Description* and *Privacy - Local Network Usage Description* (any sentence).
6. **Run it:** pick the iPhone as the run target, choose your Apple ID under Signing and Capabilities, press Run.
   Expect some compile errors the first time: this code was written without Xcode. Paste them to Claude.
7. **Stream to the Mac:** on the Mac, `cd vision && python3 -m boardvision receive session1`; it prints the
   Mac's address. On the iPhone, type that address, tap Lock exposure, then Stream. Allow Local Network when
   iOS asks. Both on the travel router; no internet needed.
8. **Read the depth:** `python3 -m boardvision depth session1 30 --corners '[[x,y],[x,y],[x,y],[x,y]]'`
   (frame 30, corners of the 8x8 area in the saved JPEG) prints which squares hold a piece and how tall it is.

What the app does now (written, NOT compiled or run): the camera with a level guide (green when pointing
straight down), distance to the table from LiDAR, Snapshot, Record, **Lock exposure** (exposure and white
balance, so the picture stops changing brightness), and **Stream** (about 6 frames a second of 1280-wide JPEG,
LiDAR depth and its confidence, to the Mac).

The Mac side is tested on synthetic data (HANDS-ON): `python3 -m pytest -q tests/test_depth.py
tests/test_receiver.py` (6 passed: 64 of 64 squares right straight down, 25 degrees off to one side, with
noise and gaps, after a move; 62 of 64 from 1.8 m with 1 cm noise). Real iPhone depth has not been seen yet.

## Next steps (in order)
1. Make it compile and run; record a real game and a few snapshots.
2. Run the Python prototype on them and see what breaks on real pieces.
3. Move the board finding and square reading on to the phone (Core ML / Vision), so it follows the game live.
4. Use the LiDAR depth for which squares are occupied (done on synthetic data: vision/boardvision/depth.py),
   then combine it with the camera for whose piece it is; later find the board's corners from depth too.
