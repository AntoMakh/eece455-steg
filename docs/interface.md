# Interface design

The Lackrypt website is plain HTML, CSS, and JavaScript served by
`web/server.py`. There is no build step. The look is a neon HUD: black glass
panels with separate cyan (`#3fd8ff`) and pink (`#ff3ad2`) neon outlines, a
faint TV-static background, Rajdhani for headings, and Share Tech Mono for
data. Caesar's laurels are the only warm colour.

## Files

| File | Purpose |
|---|---|
| `web/theme.css` | Design tokens, panels, forms, buttons, Studio, Chats, Gallery, course, Caesar, tour |
| `web/landing.css` | Landing and sign-in pages |
| `web/hud.js` | Neon panel frames, page transitions, and the EncryptButton |
| `web/caesar.js` | Caesar: drawing, idle animations, menu, hide/reveal helpers, quick answers |
| `web/tour.js` | Guided tour with a moving spotlight |
| `web/course.js` | The Learn course: lessons, interactive visuals, quiz, and the unlock |
| `web/ascii3d.js` | The 3D ASCII padlock on the landing and sign-in pages |
| `web/landing.html`, `web/landing.js` | Landing page served at `/` to signed-out visitors |
| `web/login.html`, `web/login.js` | Sign-in and account creation |
| `web/index.html` | The workspace at `/app` |
| `web/accounts.js` | Session, Chats, and Gallery |

## Building blocks

- **Panel frames.** Any element with class `hud` gets the reference frame: a
  cyan chamfered outline with a notch, pink lines offset around two corners,
  and a thick accent bar. `hud.js` draws it as SVG and redraws on resize.
  `data-hud="plain"` drops the pink accents.
- **EncryptButton.** Add `data-encrypt` to a button for HUD corner brackets,
  a scan beam, lock / terminal / unlock icons, and a label that scrambles and
  resolves on hover or keyboard focus. It is a plain-JS version of the team's
  React `EncryptButton`. `data-xb-done="eye"` changes the final icon.
  Existing code may keep setting `textContent`; the button rebuilds itself.
- **Routes.** `#learn`, `#studio`, `#studio/reveal`, `#chats`, `#gallery`,
  `#analyze`, and `#analyze/text`. Older addresses such as `#sender` and
  `#receiver` redirect. Pages enter with a short rise-and-fade.
- **Events.** The Studio dispatches `lackrypt:hidden` (method, key, file name),
  `lackrypt:revealed` (method, message), and `lackrypt:failed` (operation,
  message). Caesar listens to name the method after a reveal.

## Onboarding

New accounts are locked to **Learn** until they pass the quiz (6 of 8). The
seven lessons go from encryption versus steganography, through pixel bits,
LSB, zero-width text, Fourier blocks, and diffusion noise, to detection. Each
has an interactive visual. Progress is stored per account on the server
(`/api/account/progress`). After passing, **Start Caesar's tour** walks
through the real pages.

## Caesar

Caesar is a scripted helper, not an AI. He floats, blinks, glances around,
and changes expression with what he is doing. His menu can:

- **Hide a message for me**: asks which algorithm, then the carrier and the
  secret, fills in the Studio, and returns the file and key.
- **Reveal a message for me**: takes a file and key, runs the Studio's
  decoders, and names the method that worked.
- **Take the tour**, **Take me somewhere**, and **Quick answers**.

## Motion and accessibility

Every animation stops under the system reduce-motion setting and the
**Pause motion** button. Focus outlines stay visible, text meets 4.5:1
contrast on the dark background, errors use red with an icon and words, and
pages have no horizontal scrolling at 390 pixels wide.
