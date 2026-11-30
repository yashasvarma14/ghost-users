# CampusEats: the fixed store

A static snapshot of CampusEats after its usability fixes. It needs no server code, no API key and no agents: just HTML, CSS, JavaScript and six photos.

**Where it came from:** Ghost Users found five usability issues on the flawed variant (B). A fixing pass addressed them:
- a labeled "Cart (n)" link in the header
- "Continue shopping" and "Go to checkout" in place of "Continue" and "Proceed"
- no popup over the Place order button
- an "Added to cart · View cart" notice
- a CVC field

In verification, 15 of 15 AI test sessions completed an order on this version, compared with 60% on the flawed one. It's a demo store: no real orders are placed, and the cart lives in the browser's localStorage.

## Publish on GitHub Pages

1. Put the contents of this folder in a GitHub repository (at the root, or in a `docs/` folder).
2. In the repository, go to **Settings → Pages → Build and deployment**. Choose **Deploy from a branch**, then pick the branch and the folder.
3. After a minute it's live at `https://<your-username>.github.io/<repo-name>/`.

All paths are relative, so it works from a project sub-folder like that. That was tested by serving it from a sub-path and placing an order end to end.

## Files

| File | What it is |
|---|---|
| `index.html`, `item.html`, `cart.html`, `checkout.html`, `confirmation.html` | the five pages |
| `layout.js` | header (with the labeled cart) and footer |
| `shared/store.js` | menu, prices, cart and order logic |
| `shared/style.css` | styles |
| `shared/img/` | food photos (Unsplash License, see `CREDITS.md`) |
