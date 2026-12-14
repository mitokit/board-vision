// Camera view with a level guide, LiDAR distance, Snapshot and Record buttons.
// NOT YET COMPILED (see ios/README.md).

import ARKit
import SwiftUI

struct ContentView: View {
    @StateObject private var capture = CaptureSession()

    var body: some View {
        ZStack {
            CameraView(session: capture.session).ignoresSafeArea()
            BoardGuide().stroke(levelColour, lineWidth: 3).padding(40)
            VStack {
                HStack {
                    Label(String(format: "Tilt %.0f°", capture.tiltDegrees), systemImage: "level")
                    Spacer()
                    if let d = capture.distanceToTable {
                        Label(String(format: "%.2f m", d), systemImage: capture.hasLiDAR ? "ruler" : "square.dashed")
                    }
                }
                .font(.headline).padding(10).background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 12))
                Spacer()
                Text(capture.status).font(.footnote).padding(8)
                    .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 8))
                HStack(spacing: 40) {
                    Button { capture.snapshot() } label: {
                        Label("Snapshot", systemImage: "camera").font(.title3)
                    }
                    Button { capture.toggleRecording() } label: {
                        Label(capture.isRecording ? "Stop" : "Record",
                              systemImage: capture.isRecording ? "stop.circle.fill" : "record.circle")
                            .font(.title3).foregroundStyle(capture.isRecording ? .red : .primary)
                    }
                }
                .buttonStyle(.borderedProminent).padding(.bottom, 30)
            }
            .padding()
        }
        .onAppear { capture.start() }
    }

    /// Green when the phone points nearly straight down (best for reading squares).
    private var levelColour: Color {
        capture.tiltDegrees < 8 ? .green : (capture.tiltDegrees < 20 ? .yellow : .red)
    }
}

/// A square frame to line the board up in.
struct BoardGuide: Shape {
    func path(in rect: CGRect) -> Path {
        let side = min(rect.width, rect.height)
        let r = CGRect(x: rect.midX - side / 2, y: rect.midY - side / 2, width: side, height: side)
        return Path(r)
    }
}

/// Shows the AR session's camera feed.
struct CameraView: UIViewRepresentable {
    let session: ARSession
    func makeUIView(context: Context) -> ARSCNView {
        let v = ARSCNView()
        v.session = session
        v.automaticallyUpdatesLighting = false
        return v
    }
    func updateUIView(_ uiView: ARSCNView, context: Context) {}
}
