/* Measurement page: grid cell picker and the Wi-Fi "Refresh" button. */
(function () {
  "use strict";

  /* ---- Grid cell picker -------------------------------------------------- */
  var picker = document.querySelector("[data-grid-picker]");
  if (picker) {
    var xInput = document.getElementById("x");
    var yInput = document.getElementById("y");
    var summary = document.querySelector("[data-selected-cell]");
    var buttons = Array.prototype.slice.call(picker.querySelectorAll("[data-cell]"));

    var findButton = function (x, y) {
      return picker.querySelector('[data-cell][data-x="' + x + '"][data-y="' + y + '"]');
    };

    var highlight = function (x, y) {
      buttons.forEach(function (button) {
        var isSelected =
          Number(button.getAttribute("data-x")) === x &&
          Number(button.getAttribute("data-y")) === y;
        button.classList.toggle("is-selected", isSelected);
        button.setAttribute("aria-pressed", String(isSelected));
      });

      if (x && y) {
        summary.textContent = "Selected cell: X " + x + ", Y " + y + ".";
      } else {
        summary.textContent = "No cell selected.";
      }
    };

    var selectCell = function (x, y) {
      xInput.value = String(x);
      yInput.value = String(y);
      highlight(x, y);
    };

    picker.addEventListener("click", function (event) {
      var button = event.target.closest("[data-cell]");
      if (!button) {
        return;
      }
      selectCell(
        Number(button.getAttribute("data-x")),
        Number(button.getAttribute("data-y"))
      );
    });

    /* Keep the highlight in step when the coordinates are typed by hand. */
    var syncFromInputs = function () {
      var x = parseInt(xInput.value, 10);
      var y = parseInt(yInput.value, 10);
      var button = findButton(x, y);
      highlight(button ? x : null, button ? y : null);
    };
    xInput.addEventListener("input", syncFromInputs);
    yInput.addEventListener("input", syncFromInputs);

    syncFromInputs();
  }

  /* ---- Wi-Fi panel refresh ----------------------------------------------- */
  document.addEventListener("click", function (event) {
    var trigger = event.target.closest("[data-wifi-refresh]");
    if (!trigger) {
      return;
    }
    event.preventDefault();

    var panel = document.querySelector("[data-wifi-body]");
    var url = trigger.getAttribute("data-wifi-url");
    if (!panel || !url) {
      window.location.reload();
      return;
    }

    trigger.classList.add("is-loading");
    trigger.setAttribute("aria-busy", "true");

    fetch(url, { headers: { Accept: "text/html" } })
      .then(function (response) {
        if (!response.ok) {
          throw new Error("HTTP " + response.status);
        }
        return response.text();
      })
      .then(function (html) {
        panel.innerHTML = html;
      })
      .catch(function () {
        /* Fall back to a normal page reload so the reading is still shown. */
        window.location.reload();
      })
      .then(function () {
        trigger.classList.remove("is-loading");
        trigger.removeAttribute("aria-busy");
      });
  });
})();
