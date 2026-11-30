// Variant A (clean) header + footer.
// The cart is a labeled pill in the top-right with a live count - the place
// most people expect it to be.
function renderLayout() {
  document.getElementById("header").innerHTML = `
    <div class="demo-banner">Demo store for usability testing. No real orders are placed.</div>
    <header class="site-header">
      <a class="logo" href="index.html"><svg width="26" height="26" viewBox="0 0 26 26" aria-hidden="true"><rect width="26" height="26" rx="7" fill="#1f4d3a"/><path d="M7 15.5c0-3.6 2.7-6.5 6-6.5s6 2.9 6 6.5" fill="none" stroke="#f6f3ee" stroke-width="1.8" stroke-linecap="round"/><path d="M5.5 15.5h15" stroke="#f6f3ee" stroke-width="1.8" stroke-linecap="round"/></svg>CampusEats</a>
      <nav>
        <a href="index.html">Menu</a>
        <a class="cart-link" id="cart-link" href="cart.html"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="9" cy="21" r="1"/><circle cx="20" cy="21" r="1"/><path d="M1 1h4l2.7 13.4a2 2 0 0 0 2 1.6h9.7a2 2 0 0 0 2-1.6L23 6H6"/></svg><span>Cart (<span id="cart-count">0</span>)</span></a>
      </nav>
    </header>`;
  document.getElementById("footer").innerHTML = `
    <footer class="site-footer">
      <div><a href="#">About</a><a href="#">Hours</a><a href="#">Contact</a></div>
      <div>© CampusEats · Campus dining, ordered ahead</div>
    </footer>`;
  const refresh = () => (document.getElementById("cart-count").textContent = cartCount());
  refresh();
  document.addEventListener("cart-changed", refresh);
}
renderLayout();
