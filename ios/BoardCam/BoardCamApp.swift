// BoardCam: first iPhone skeleton for board-vision.
// Shows the camera, tells you whether the phone is level over the board,
// reads LiDAR depth where the phone has it, and saves snapshots and videos
// that the Python prototype (vision/) can read.
// NOT YET COMPILED: written in a cloud session without Xcode. See ios/README.md.

import SwiftUI

@main
struct BoardCamApp: App {
    var body: some Scene {
        WindowGroup {
            ContentView()
        }
    }
}
