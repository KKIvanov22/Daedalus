/** Browser-only expiry regression on a separate loopback host/cookie jar.
 * Run while the normal Docker client is on 127.0.0.1:3000. Stop with q + Enter.
 * Does not change backend token lifetimes or the normal application's cookies.
 */
import http from "node:http";

const hostname = "127.0.0.2", port = 3100;
const server = http.createServer((request, response) => {
  if (request.headers.host !== `${hostname}:${port}` || (request.headers.origin && request.headers.origin !== `http://${hostname}:${port}`)) {
    response.writeHead(400).end();
    return;
  }
  const upstreamHeaders = { ...request.headers, host: "127.0.0.1:3000", connection: "close" };
  if (upstreamHeaders.origin) upstreamHeaders.origin = "http://127.0.0.1:3000";
  const upstream = http.request({ hostname: "127.0.0.1", port: 3000, path: request.url, method: request.method, headers: upstreamHeaders }, incoming => {
    const headers = { ...incoming.headers };
    if (headers["set-cookie"]) headers["set-cookie"] = headers["set-cookie"].map(cookie =>
      cookie.startsWith("pcb_access=") && !/Max-Age=0/i.test(cookie) ? cookie.replace(/Max-Age=\d+/i, "Max-Age=2") : cookie);
    response.writeHead(incoming.statusCode ?? 502, headers);
    incoming.pipe(response);
  });
  upstream.on("error", () => { if (!response.headersSent) response.writeHead(502); response.end("Local test upstream unavailable."); });
  request.on("aborted", () => upstream.destroy());
  request.pipe(upstream);
});
server.listen(port, hostname, () => console.log(`Session-expiry browser proxy ready at http://${hostname}:${port}; access-cookie lifetime: 2 seconds. Type q to stop.`));
process.stdin.setEncoding("utf8");
process.stdin.on("data", value => {
  if (value.trim() === "q") {
    server.closeAllConnections();
    server.close(() => process.exit(0));
  }
});
