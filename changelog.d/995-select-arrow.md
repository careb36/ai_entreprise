Fixed

* **The arrow of a select shows again (issue #995).** It was a `data:` image, which the page's Content-Security-Policy does not allow, so every select looked like a text field. It is now a file served with the app (`frontend/public/select-chevron-dark.svg` and `frontend/public/select-chevron-light.svg`); the policy did not change, and a test keeps `data:` images out of the styles.
