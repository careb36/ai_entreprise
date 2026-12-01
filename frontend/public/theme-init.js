/*
 * The theme, set before the page paints (docs/contexts/frontend.md, Themes).
 *
 * index.html loads this file in <head>, before the stylesheet and the app, so
 * the first frame already has the right colours: no flash of the dark theme
 * for someone who chose light, or the other way round. It is a plain file
 * served from the page's own origin, which the desktop app's policy
 * (`script-src 'self'`) allows where an inline script would be refused.
 *
 * It reads what `src/lib/theme.ts` writes, and the two must agree
 * (src/lib/theme.test.ts runs this file against it):
 *   - `fabrique-theme` holds each person's choice by user id:
 *     {"<user_id>": "system" | "light" | "dark"};
 *   - the signed-in person is the `user` the auth store keeps in
 *     `fabrique-auth-storage` (never a credential: the session is a cookie).
 * No choice, no person or no storage (a private window, blocked site data)
 * means System: the operating system's prefers-color-scheme, dark when it
 * says nothing.
 */
(function () {
  var choice = 'system'
  try {
    var auth = JSON.parse(window.localStorage.getItem('fabrique-auth-storage') || 'null')
    var user = auth && auth.state && auth.state.user ? auth.state.user.user_id : null
    var choices = JSON.parse(window.localStorage.getItem('fabrique-theme') || 'null')
    var mine = user !== null && user !== undefined && choices && typeof choices === 'object' ? choices[String(user)] : null
    if (mine === 'light' || mine === 'dark' || mine === 'system') choice = mine
  } catch (e) {
    // Storage unreadable: follow the system.
  }
  var light = choice === 'light' || (choice === 'system' && typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-color-scheme: light)').matches)
  var theme = light ? 'light' : 'dark'
  var root = document.documentElement
  root.setAttribute('data-theme', theme)
  // The browser's own canvas and controls follow before the stylesheet arrives.
  root.style.colorScheme = theme
})()
