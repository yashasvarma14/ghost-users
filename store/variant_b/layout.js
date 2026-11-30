// Variant B (flawed) header + footer.
//
// PLANTED FLAW F1: there is no cart link in the header. The only way to the
// cart is a small grey cart icon in the footer with no text, no title and no
// aria-label. To a screen reader (and to our element extractor) it's just an
// empty link, which is exactly how a real user who never scrolls down sees it.
function renderLayout() {
  document.getElementById("header").innerHTML = `
    <div class="demo-banner">Demo store for usability testing. No real orders are placed.</div>
    <header class="site-header">
      <a class="logo" href="index.html"><svg width="26" height="26" viewBox="0 0 26 26" aria-hidden="true"><rect width="26" height="26" rx="7" fill="#1f4d3a"/><path d="M7 15.5c0-3.6 2.7-6.5 6-6.5s6 2.9 6 6.5" fill="none" stroke="#f6f3ee" stroke-width="1.8" stroke-linecap="round"/><path d="M5.5 15.5h15" stroke="#f6f3ee" stroke-width="1.8" stroke-linecap="round"/></svg>CampusEats</a>
      <nav>
        <a href="index.html">Menu</a>
      </nav>
    </header>`;
  document.getElementById("footer").innerHTML = `
    <footer class="site-footer">
      <div><a href="#">About</a><a href="#">Hours</a><a href="#">Contact</a></div>
      <div>
        <a href="cart.html" id="footer-cart" style="margin:0;opacity:.55">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#bbb" stroke-width="2"
               stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <circle cx="9" cy="21" r="1"/><circle cx="20" cy="21" r="1"/>
            <path d="M1 1h4l2.7 13.4a2 2 0 0 0 2 1.6h9.7a2 2 0 0 0 2-1.6L23 6H6"/>
          </svg>
        </a>
        <span style="margin-left:14px">© CampusEats · Campus dining, ordered ahead</span>
      </div>
    </footer>`;
}
renderLayout();
