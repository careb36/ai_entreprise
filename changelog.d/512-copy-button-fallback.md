Fixed

* **Copy buttons work on a page opened by IP or hostname, and say so when they cannot.** The browser offers `navigator.clipboard` only on HTTPS, `localhost` or `127.0.0.1`; on any other address the API token's copy button, and five others (the audit statement, GitHub values, an owner action's ids, a generated id, a Glassroom message), did nothing and said nothing. They now share `lib/copyText`, which falls back to `execCommand('copy')`, and when neither works the button says "Could not copy. Select the text and copy it by hand." and the token or statement field is selected.
