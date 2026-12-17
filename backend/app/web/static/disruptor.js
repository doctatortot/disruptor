// Disruptor web UI. Everything works without this file; it only improves
// focus handling for keyboard and screen reader users.
document.addEventListener("DOMContentLoaded", function () {
  // After an action (form POST -> redirect), move focus to the result message
  // so it is read out, instead of silently starting again at the top.
  var flash = document.getElementById("flash");
  if (flash) {
    flash.focus();
  }
});
