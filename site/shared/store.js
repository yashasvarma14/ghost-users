// CampusEats shared "backend".
// Both variants use this exact same menu, pricing and cart logic on purpose:
// if the business logic were different between A and B, I couldn't say the
// A/B difference came from the UX flaws. Only the HTML/UI differs per variant.
//
// The cart lives in localStorage. That's per-origin, and A and B run on
// different ports, so their carts never leak into each other. Playwright also
// gives each run a fresh browser context, so every ghost starts with an empty cart.

const MENU = [
  { id: "burrito", name: "Classic Burrito", price: 9.49, category: "Wraps", tone: "#e8dcc7",
    desc: "Rice, black beans, chicken, pico, cheese, wrapped in a warm flour tortilla." },
  // The bowl is a deliberate distractor: it sounds like a burrito but isn't one.
  { id: "bowl", name: "Burrito Bowl", price: 10.29, category: "Bowls", tone: "#dbe3d2",
    desc: "Everything from the burrito, minus the tortilla, served in a bowl." },
  { id: "tacos", name: "Street Tacos (3)", price: 8.99, category: "Tacos", tone: "#ecd9cc",
    desc: "Three corn tortillas with carne asada, onion and cilantro." },
  { id: "quesadilla", name: "Cheese Quesadilla", price: 7.99, category: "Grill", tone: "#efe2c0",
    desc: "Melted three-cheese blend in a grilled tortilla. Comes with salsa." },
  { id: "nachos", name: "Loaded Nachos", price: 6.49, category: "Sides", tone: "#e6d6c6",
    desc: "Tortilla chips, queso, jalapeños, sour cream." },
  { id: "horchata", name: "Horchata", price: 2.99, category: "Drinks", tone: "#e2dfec",
    desc: "Sweet cinnamon rice drink, 16 oz." },
];

// Size upcharges. A large burrito still fits under $15, two burritos don't.
// That makes the goal "one burrito under $15" actually checkable.
const SIZES = {
  regular: { label: "Regular", extra: 0 },
  large: { label: "Large (+$2.50)", extra: 2.5 },
};

const TAX_RATE = 0.0825;
const SERVICE_FEE = 0.99;
const CART_KEY = "ce_cart";
const ORDER_KEY = "ce_last_order";

function money(n) {
  return "$" + n.toFixed(2);
}

// Food photo tile (Unsplash License, see shared/img/CREDITS.md). Decorative only, so it's hidden
// from assistive tech and from the ghosts' element list; the dish name next to it does the work.
// Identical for both variants, so photos can't explain any A/B difference.
function tileHtml(item) {
  return `<div class="tile photo" style="background:${item.tone}" aria-hidden="true">
      <img src="/shared/img/${item.id}.jpg" alt="" loading="eager"><span class="cat">${item.category}</span></div>`;
}

function findItem(id) {
  return MENU.find((m) => m.id === id);
}

function getCart() {
  try {
    return JSON.parse(localStorage.getItem(CART_KEY) || "[]");
  } catch (e) {
    return [];
  }
}

function saveCart(cart) {
  localStorage.setItem(CART_KEY, JSON.stringify(cart));
  // Let any header/footer badge refresh itself.
  document.dispatchEvent(new Event("cart-changed"));
}

function addToCart(id, size, qty) {
  const cart = getCart();
  const existing = cart.find((l) => l.id === id && l.size === size);
  if (existing) existing.qty += qty;
  else cart.push({ id, size, qty });
  saveCart(cart);
}

function changeQty(index, delta) {
  const cart = getCart();
  if (!cart[index]) return;
  cart[index].qty += delta;
  if (cart[index].qty <= 0) cart.splice(index, 1);
  saveCart(cart);
}

function removeLine(index) {
  const cart = getCart();
  cart.splice(index, 1);
  saveCart(cart);
}

function lineUnitPrice(line) {
  const item = findItem(line.id);
  return item.price + (SIZES[line.size] ? SIZES[line.size].extra : 0);
}

function cartCount() {
  return getCart().reduce((n, l) => n + l.qty, 0);
}

function cartTotals() {
  const cart = getCart();
  const subtotal = cart.reduce((s, l) => s + lineUnitPrice(l) * l.qty, 0);
  const tax = subtotal * TAX_RATE;
  const fee = cart.length ? SERVICE_FEE : 0;
  return { subtotal, tax, fee, total: subtotal + tax + fee };
}

function placeOrder(details) {
  // No network call here at all - nothing ever leaves the browser.
  const totals = cartTotals();
  const order = {
    number: "CE-" + Math.floor(1000 + Math.random() * 9000),
    lines: getCart(),
    totals,
    name: details.name || "",
    placedAt: new Date().toISOString(),
  };
  localStorage.setItem(ORDER_KEY, JSON.stringify(order));
  localStorage.removeItem(CART_KEY);
  return order;
}

function getLastOrder() {
  try {
    return JSON.parse(localStorage.getItem(ORDER_KEY) || "null");
  } catch (e) {
    return null;
  }
}

// Renders the cart lines + totals into a container. Used by both cart pages so
// the cart table itself is identical across variants.
function renderCartTable(container) {
  const cart = getCart();
  if (!cart.length) {
    container.innerHTML = '<p class="empty">Your cart is empty.</p>';
    return;
  }
  const t = cartTotals();
  let rows = cart
    .map((l, i) => {
      const item = findItem(l.id);
      return `<tr>
        <td><span class="item-name">${item.name}</span><div class="muted">${SIZES[l.size].label.replace(/ \(.*\)/, "")}</div></td>
        <td class="qty">
          <button class="qty-btn" aria-label="Decrease quantity of ${item.name}" onclick="changeQty(${i},-1)">−</button>
          <span>${l.qty}</span>
          <button class="qty-btn" aria-label="Increase quantity of ${item.name}" onclick="changeQty(${i},1)">+</button>
        </td>
        <td class="num">${money(lineUnitPrice(l) * l.qty)}</td>
        <td><button class="link-btn" onclick="removeLine(${i})">Remove</button></td>
      </tr>`;
    })
    .join("");
  container.innerHTML = `<table class="cart-table">
      <thead><tr><th>Item</th><th>Qty</th><th class="num">Price</th><th></th></tr></thead>
      <tbody>${rows}</tbody>
    </table>
    <div class="totals">
      <div><span>Subtotal</span><span>${money(t.subtotal)}</span></div>
      <div><span>Tax (8.25%)</span><span>${money(t.tax)}</span></div>
      <div><span>Service fee</span><span>${money(t.fee)}</span></div>
      <div class="grand"><span>Total</span><span id="cart-total">${money(t.total)}</span></div>
    </div>`;
}
