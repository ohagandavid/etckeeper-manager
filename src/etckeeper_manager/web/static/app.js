// Progressive UI helpers for Etckeeper Manager.
(function () {
  function formatCountdown(totalSeconds) {
    var minutes = Math.floor(totalSeconds / 60);
    var seconds = totalSeconds % 60;
    return minutes + ":" + (seconds < 10 ? "0" : "") + seconds;
  }

  function startCountdown() {
    var element = document.getElementById("rollback-countdown");
    if (!element) {
      return;
    }
    var remaining = parseInt(
      element.getAttribute("data-remaining-seconds") || "0",
      10
    );
    if (isNaN(remaining) || remaining < 0) {
      remaining = 0;
    }
    element.textContent = formatCountdown(remaining);
    if (element.dataset.countdownTimer) {
      clearInterval(Number(element.dataset.countdownTimer));
    }
    var timer = setInterval(function () {
      if (!document.body.contains(element)) {
        clearInterval(timer);
        return;
      }
      remaining = Math.max(0, remaining - 1);
      element.textContent = formatCountdown(remaining);
      if (remaining === 0) {
        clearInterval(timer);
      }
    }, 1000);
    element.dataset.countdownTimer = String(timer);
  }

  document.addEventListener("DOMContentLoaded", startCountdown);
  document.addEventListener("htmx:afterSwap", startCountdown);
})();
