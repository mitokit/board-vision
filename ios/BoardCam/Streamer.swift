// Sends camera frames and LiDAR depth to the Mac over the local network (no internet needed).
// One message per frame: 4-byte big-endian header length, a JSON header, then the parts the header lists
// (JPEG image, depth as 32-bit floats in metres, depth confidence as bytes). The Mac side is
// vision/boardvision/receiver.py.
// NOT YET COMPILED: written in a cloud session without Xcode (see ios/README.md).

import Foundation
import Network

final class Streamer {
    private var connection: NWConnection?
    private let queue = DispatchQueue(label: "boardcam.stream")
    private(set) var connected = false
    // Only one frame is ever in flight: if the network is slower than the camera, frames are skipped, never queued.
    private var busy = false
    var onState: ((String) -> Void)?

    func connect(host: String, port: UInt16 = 5577) {
        disconnect()
        guard let p = NWEndpoint.Port(rawValue: port), !host.isEmpty else {
            onState?("Type the Mac's address first")
            return
        }
        let c = NWConnection(host: NWEndpoint.Host(host), port: p, using: .tcp)
        c.stateUpdateHandler = { [weak self] state in
            guard let self else { return }
            switch state {
            case .ready:
                self.connected = true
                self.onState?("Streaming to \(host)")
            case .waiting(let e):
                self.onState?("Waiting for the Mac (\(e.localizedDescription)). Is the receiver running?")
            case .failed(let e):
                self.connected = false
                self.onState?("Connection failed: \(e.localizedDescription)")
            case .cancelled:
                self.connected = false
            default:
                break
            }
        }
        c.start(queue: queue)
        connection = c
    }

    func disconnect() {
        connection?.cancel()
        connection = nil
        connected = false
        busy = false
    }

    /// True when a new frame can be sent now.
    var ready: Bool { connected && !busy }

    func send(header: [String: Any], parts: [Data]) {
        guard let c = connection, connected, !busy,
              let h = try? JSONSerialization.data(withJSONObject: header) else { return }
        var msg = Data()
        var n = UInt32(h.count).bigEndian
        withUnsafeBytes(of: &n) { msg.append(contentsOf: $0) }
        msg.append(h)
        for part in parts { msg.append(part) }
        busy = true
        c.send(content: msg, completion: .contentProcessed { [weak self] error in
            self?.busy = false
            if let error { self?.onState?("Send failed: \(error.localizedDescription)") }
        })
    }
}
