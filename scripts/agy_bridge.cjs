// Runs inside the same AppContainer as the client. No outbound network calls.
// Each frame is a stream number, a byte count and an opaque payload.
const fs = require('node:fs')
const net = require('node:net')
const clients = new Map()
let next = 1

function send(id, data) {
  const header = Buffer.alloc(8)
  header.writeUInt32BE(id)
  header.writeUInt32BE(data.length, 4)
  const packet = Buffer.concat([header, data])
  for (let pos = 0; pos < packet.length;) {
    pos += fs.writeSync(1, packet, pos, packet.length - pos)
  }
}

const server = net.createServer(socket => {
  if (next > 64 || clients.size >= 16) return socket.destroy()
  const id = next++
  clients.set(id, socket)
  socket.setTimeout(135000, () => socket.destroy())
  socket.on('data', bytes => {
    for (let i = 0; i < bytes.length; i += 65536) send(id, bytes.subarray(i, i + 65536))
  })
  socket.on('error', () => socket.destroy())
  socket.on('close', () => {
    clients.delete(id)
    send(id, Buffer.alloc(0))
  })
})

let pending = Buffer.alloc(0)
const input = fs.createReadStream(null, {fd: 0, autoClose: false})
input.on('end', () => process.exit(0))
input.on('data', data => {
  pending = Buffer.concat([pending, data])
  while (pending.length >= 8) {
    const id = pending.readUInt32BE(0)
    const size = pending.readUInt32BE(4)
    if (size > 65536) process.exit(3)
    if (pending.length < size + 8) return
    const target = clients.get(id)
    if (target) {
      if (!size) target.end()
      else if (target.writableLength > 1048576) target.destroy()
      else target.write(pending.subarray(8, 8 + size))
    }
    pending = pending.subarray(8 + size)
  }
})
server.listen(0, '127.0.0.1', () => send(0, Buffer.from(String(server.address().port))))
