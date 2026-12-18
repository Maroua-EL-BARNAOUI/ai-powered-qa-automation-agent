"""Loopback-only QA fixture with deterministic, synthetic shopping-cart data."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAGE = b"""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<title>QA Demo Cart</title>
<style>
body { background:#f4f7fb;color:#14253d;font:17px system-ui;margin:0;padding:4rem 1.5rem }
main { margin:auto;max-width:32rem;background:white;padding:2rem;border-radius:1rem }
input,button { font:inherit;padding:.5rem }
button { background:#214f98;color:white;border:0;border-radius:.35rem }
[role=alert] { color:#a02020 }
</style>
<main>
<h1>Shopping cart</h1>
<p>Canvas tote &middot; Five available</p>
<form>
  <label for="quantity">Quantity</label>
  <input id="quantity" data-testid="line-quantity" inputmode="numeric" value="2">
  <button>Save cart</button>
</form>
<p role="status" data-testid="cart-status">Cart ready</p>
<p role="alert" data-testid="cart-error"></p>
</main>
<script>
const quantity = document.querySelector("#quantity");
const status = document.querySelector("[role=status]");
const error = document.querySelector("[role=alert]");
quantity.value = sessionStorage.getItem("quantity") || "2";
document.querySelector("form").addEventListener("submit", (event) => {
  event.preventDefault();
  const value = quantity.value.trim();
  if (!/^[1-5]$/.test(value)) {
    error.textContent = "Enter a whole number from 1 to 5";
    status.textContent = "Quantity unchanged";
    console.info("Cart validation rejected the new quantity.");
    return;
  }
  sessionStorage.setItem("quantity", value);
  error.textContent = "";
  status.textContent = "Cart saved";
  console.info("Cart quantity saved.");
});
</script>
"""


class DemoHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/cart":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(PAGE)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(PAGE)
        else:
            self.send_error(404)

    def log_message(self, _format, *_args):
        return


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default=8765, type=int)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), DemoHandler) as server:
        print(
            f"Local cart fixture available at http://127.0.0.1:{server.server_port}/cart",
            flush=True,
        )
        server.serve_forever()
