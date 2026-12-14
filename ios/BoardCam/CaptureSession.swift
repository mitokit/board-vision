// The AR session: camera frames, LiDAR depth (if the phone has it), the table plane,
// how level the phone is, and saving snapshots and recordings.
// NOT YET COMPILED (see ios/README.md).

import ARKit
import AVFoundation
import Combine
import UIKit

final class CaptureSession: NSObject, ObservableObject, ARSessionDelegate {
    let session = ARSession()

    @Published var hasLiDAR = false
    @Published var tiltDegrees: Double = 0        // 0 = camera pointing straight down
    @Published var distanceToTable: Float?        // metres, from LiDAR or the detected plane
    @Published var isRecording = false
    @Published var status = "Starting camera…"

    private var writer: AVAssetWriter?
    private var writerInput: AVAssetWriterInput?
    private var adaptor: AVAssetWriterInputPixelBufferAdaptor?
    private var recordStart: TimeInterval?
    private var lastFrame: ARFrame?
    private let queue = DispatchQueue(label: "boardcam.writer")

    override init() {
        super.init()
        session.delegate = self
    }

    func start() {
        let config = ARWorldTrackingConfiguration()
        config.planeDetection = [.horizontal]
        if ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth) {
            config.frameSemantics.insert(.sceneDepth)
            hasLiDAR = true
        }
        // the highest-resolution video format the phone offers, for reading small pieces
        if let best = ARWorldTrackingConfiguration.supportedVideoFormats.max(by: {
            $0.imageResolution.width * $0.imageResolution.height < $1.imageResolution.width * $1.imageResolution.height
        }) {
            config.videoFormat = best
        }
        session.run(config)
        status = hasLiDAR ? "LiDAR on. Hold the phone flat above the board." : "No LiDAR on this phone: camera only."
    }

    // MARK: - Per frame

    func session(_ session: ARSession, didUpdate frame: ARFrame) {
        lastFrame = frame
        // tilt: angle between the camera's viewing direction and straight down
        let t = frame.camera.transform
        let viewDir = -simd_make_float3(t.columns.2)          // camera looks along -Z
        let down = simd_float3(0, -1, 0)
        let cosA = simd_dot(simd_normalize(viewDir), down)
        let tilt = Double(acos(max(-1, min(1, cosA)))) * 180 / .pi

        var dist: Float?
        if let depth = frame.sceneDepth?.depthMap {
            dist = centreDepth(depth)
        } else if let plane = frame.anchors.compactMap({ $0 as? ARPlaneAnchor }).first {
            dist = abs(t.columns.3.y - plane.transform.columns.3.y)
        }
        DispatchQueue.main.async {
            self.tiltDegrees = tilt
            self.distanceToTable = dist
        }
        if isRecording { append(frame) }
    }

    private func centreDepth(_ map: CVPixelBuffer) -> Float? {
        CVPixelBufferLockBaseAddress(map, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(map, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddress(map) else { return nil }
        let w = CVPixelBufferGetWidth(map), h = CVPixelBufferGetHeight(map)
        let row = CVPixelBufferGetBytesPerRow(map)
        let p = base.advanced(by: (h / 2) * row).assumingMemoryBound(to: Float32.self)
        return p[w / 2]
    }

    // MARK: - Snapshot: photo + depth + camera details, for vision/ to read

    func snapshot() {
        guard let frame = lastFrame else { return }
        let stamp = Self.stamp()
        let dir = Self.outputDir()
        let ci = CIImage(cvPixelBuffer: frame.capturedImage)
        let ctx = CIContext()
        if let jpeg = ctx.jpegRepresentation(of: ci, colorSpace: CGColorSpaceCreateDeviceRGB()) {
            try? jpeg.write(to: dir.appendingPathComponent("snap-\(stamp).jpg"))
        }
        if let depth = frame.sceneDepth?.depthMap {
            try? Self.rawFloats(depth).write(to: dir.appendingPathComponent("snap-\(stamp)-depth.f32"))
        }
        let k = frame.camera.intrinsics
        let info: [String: Any] = [
            "image": [frame.camera.imageResolution.width, frame.camera.imageResolution.height],
            "intrinsics": [k.columns.0.x, k.columns.1.y, k.columns.2.x, k.columns.2.y],
            "tilt_degrees": tiltDegrees,
            "distance_m": distanceToTable ?? -1,
            "depth_size": frame.sceneDepth.map { [CVPixelBufferGetWidth($0.depthMap), CVPixelBufferGetHeight($0.depthMap)] } ?? [],
        ]
        if let json = try? JSONSerialization.data(withJSONObject: info, options: [.prettyPrinted]) {
            try? json.write(to: dir.appendingPathComponent("snap-\(stamp).json"))
        }
        status = "Saved snap-\(stamp) (Files app → On My iPhone → BoardCam)"
    }

    private static func rawFloats(_ map: CVPixelBuffer) -> Data {
        CVPixelBufferLockBaseAddress(map, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(map, .readOnly) }
        let h = CVPixelBufferGetHeight(map), row = CVPixelBufferGetBytesPerRow(map)
        let w = CVPixelBufferGetWidth(map)
        var data = Data(capacity: w * h * 4)
        let base = CVPixelBufferGetBaseAddress(map)!
        for y in 0..<h {
            data.append(Data(bytes: base.advanced(by: y * row), count: w * 4))
        }
        return data
    }

    // MARK: - Recording the camera stream to an .mp4

    func toggleRecording() {
        isRecording ? stopRecording() : startRecording()
    }

    private func startRecording() {
        guard let frame = lastFrame else { return }
        let url = Self.outputDir().appendingPathComponent("game-\(Self.stamp()).mp4")
        let size = frame.camera.imageResolution
        do {
            let w = try AVAssetWriter(outputURL: url, fileType: .mp4)
            let input = AVAssetWriterInput(mediaType: .video, outputSettings: [
                AVVideoCodecKey: AVVideoCodecType.h264,
                AVVideoWidthKey: Int(size.width),
                AVVideoHeightKey: Int(size.height),
            ])
            input.expectsMediaDataInRealTime = true
            let ad = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: nil)
            w.add(input)
            w.startWriting()
            w.startSession(atSourceTime: .zero)
            writer = w; writerInput = input; adaptor = ad; recordStart = nil
            isRecording = true
            status = "Recording… start from the opening position"
        } catch {
            status = "Could not start recording: \(error.localizedDescription)"
        }
    }

    private func append(_ frame: ARFrame) {
        let buffer = frame.capturedImage
        let ts = frame.timestamp
        queue.async {
            guard let input = self.writerInput, let ad = self.adaptor, input.isReadyForMoreMediaData else { return }
            if self.recordStart == nil { self.recordStart = ts }
            let t = CMTime(seconds: ts - (self.recordStart ?? ts), preferredTimescale: 600)
            ad.append(buffer, withPresentationTime: t)
        }
    }

    private func stopRecording() {
        isRecording = false
        queue.async {
            self.writerInput?.markAsFinished()
            self.writer?.finishWriting {
                DispatchQueue.main.async { self.status = "Saved recording (Files app → BoardCam)" }
            }
        }
    }

    // MARK: - Helpers

    static func outputDir() -> URL {
        FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
    }

    static func stamp() -> String {
        let f = DateFormatter()
        f.dateFormat = "yyyyMMdd-HHmmss"
        return f.string(from: Date())
    }
}
