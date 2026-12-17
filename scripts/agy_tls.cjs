// Fixed connectivity check. Node verifies the system-independent bundled CA chain
// and the OAuth hostname. Never send a credential, prompt or file.
const http = require('node:http')
const tls = require('node:tls')
const host = 'oauth2.googleapis.com'
const fail = () => process.exit(3)
setTimeout(fail, 15000)
const req = http.request({host: '127.0.0.1', port: Number(process.argv[1]),
  method: 'CONNECT', path: host + ':443', headers: {Host: host + ':443'}})
req.on('error', fail)
req.on('connect', (res, socket, head) => {
  if (res.statusCode !== 200 || head.length) fail()
  const client = tls.connect({socket, servername: host, rejectUnauthorized: true}, () => {
    if (!client.authorized) fail()
    client.write('HEAD / HTTP/1.1\r\nHost: oauth2.googleapis.com\r\nConnection: close\r\n\r\n')
  })
  let line = ''
  client.on('error', fail)
  client.on('data', chunk => {
    line += chunk.toString('ascii')
    if (line.length > 16384) fail()
    if (line.includes('\r\n')) process.exit(/^HTTP\/1\.[01] [234]\d\d /.test(line) ? 0 : 3)
  })
})
req.end()
