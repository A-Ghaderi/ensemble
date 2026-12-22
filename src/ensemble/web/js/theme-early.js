// Runs before first paint so there is no theme flash (a module script would run too late); js/theme.js owns it after.
// A file, not an inline script: the Content-Security-Policy allows scripts from this server only.
// Stored choice wins; otherwise dark unless the OS asks for light.
(function () {
  var t = null;
  try { t = localStorage.getItem('ensemble.theme'); } catch (e) {}
  if (t !== 'light' && t !== 'dark') {
    t = (window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches) ? 'light' : 'dark';
  }
  document.documentElement.setAttribute('data-theme', t);
})();
