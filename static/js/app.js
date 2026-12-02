/* Small page-wide behaviours: navigation, auto-submitting selects,
   the delete confirmation dialog and the grid preview on the survey form. */
(function () {
  "use strict";

  /* ---- Mobile navigation ------------------------------------------------ */
  var navToggle = document.querySelector("[data-nav-toggle]");
  var nav = document.getElementById("site-nav");
  if (navToggle && nav) {
    navToggle.addEventListener("click", function () {
      var isOpen = nav.classList.toggle("is-open");
      navToggle.setAttribute("aria-expanded", String(isOpen));
    });
  }

  /* ---- Selects that reload the page when changed ------------------------ */
  document.querySelectorAll("[data-auto-submit]").forEach(function (select) {
    select.addEventListener("change", function () {
      if (select.form.requestSubmit) {
        select.form.requestSubmit();
      } else {
        select.form.submit();
      }
    });
  });

  /* ---- Delete confirmation dialog --------------------------------------- */
  var modal = document.getElementById("confirm-modal");
  if (modal) {
    var message = modal.querySelector("[data-modal-message]");
    var form = modal.querySelector("[data-modal-form]");
    var cancelButton = modal.querySelector("button[data-modal-close]");
    var lastTrigger = null;

    var openModal = function (trigger) {
      var name = trigger.getAttribute("data-survey-name") || "this survey";
      var count = Number(trigger.getAttribute("data-measurement-count") || 0);
      message.textContent =
        'Delete "' + name + '" and its ' + count +
        (count === 1 ? " measurement" : " measurements") + "? This cannot be undone.";
      form.action = trigger.getAttribute("href");
      lastTrigger = trigger;
      modal.hidden = false;
      cancelButton.focus();
    };

    var closeModal = function () {
      modal.hidden = true;
      if (lastTrigger) {
        lastTrigger.focus();
      }
    };

    document.querySelectorAll("[data-confirm-delete]").forEach(function (link) {
      link.addEventListener("click", function (event) {
        event.preventDefault();
        openModal(link);
      });
    });

    modal.querySelectorAll("[data-modal-close]").forEach(function (element) {
      element.addEventListener("click", closeModal);
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !modal.hidden) {
        closeModal();
      }
    });
  }

  /* ---- Grid preview on the "create survey" form ------------------------- */
  var preview = document.querySelector("[data-grid-preview]");
  if (preview) {
    var widthInput = document.getElementById("grid_width");
    var heightInput = document.getElementById("grid_height");
    var previewCells = preview.querySelector("[data-grid-preview-cells]");
    var maxSize = Number(preview.getAttribute("data-max"));

    var updatePreview = function () {
      var width = parseInt(widthInput.value, 10);
      var height = parseInt(heightInput.value, 10);
      var valid =
        width >= 1 && width <= maxSize && height >= 1 && height <= maxSize;

      preview.hidden = !valid;
      if (!valid) {
        return;
      }

      previewCells.textContent = "";
      previewCells.style.setProperty("--cols", String(width));
      for (var i = 0; i < width * height; i += 1) {
        var cell = document.createElement("span");
        cell.className = "grid-preview__cell";
        previewCells.appendChild(cell);
      }
    };

    widthInput.addEventListener("input", updatePreview);
    heightInput.addEventListener("input", updatePreview);
    updatePreview();
  }
})();
