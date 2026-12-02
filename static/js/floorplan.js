/* Interactive floor-plan mapping.

   The server supplies measured points and the floor-plan image.  This script
   draws an optional IDW heat overlay (estimated) and the actual measurement
   points, records new points, and places the router marker. */
(function () {
  "use strict";

  var SVG_NS = "http://www.w3.org/2000/svg";
  var MAX_HEAT_POINTS = 250;

  var container = document.querySelector("[data-floorplan]");
  if (!container) {
    return;
  }

  var image = container.querySelector("[data-floorplan-image]");
  var canvas = container.querySelector("[data-floorplan-canvas]");
  var svg = container.querySelector("[data-floorplan-svg]");
  var status = container.querySelector("[data-floorplan-status]");
  var details = document.querySelector("[data-floorplan-details]");
  var heatToggle = document.querySelector("[data-toggle-heat]");
  var pointsToggle = document.querySelector("[data-toggle-points]");
  var thresholdSlider = document.querySelector("[data-threshold-slider]");
  var thresholdOutput = document.querySelector("[data-threshold-value]");
  var routerButton = document.querySelector("[data-router-mode]");
  var routerClear = document.querySelector("[data-router-clear]");

  var dataUrl = container.getAttribute("data-floorplan-url");
  var routerUrl = container.getAttribute("data-router-url");
  var measureUrl = container.getAttribute("data-measure-url");
  var surveyId = container.getAttribute("data-survey-id");
  var csrfToken = container.getAttribute("data-csrf-token");
  var initialPoint = container.getAttribute("data-initial-point");
  var targetSsid = container.getAttribute("data-target-ssid") || "";
  var targetBssid = container.getAttribute("data-target-bssid") || "";

  var payload = null;
  var naturalWidth = 1000;
  var naturalHeight = 700;
  var heatVisible = true;
  var pointsVisible = true;
  var threshold = -70;
  var routerMode = false;
  var pendingPoint = null;
  var selectedKey = null;
  var heatFrame = null;

  /* ---- Small helpers ----------------------------------------------------- */

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (text !== undefined && text !== null) {
      node.textContent = String(text);
    }
    return node;
  }

  function svgNode(tag, attributes) {
    var node = document.createElementNS(SVG_NS, tag);
    Object.keys(attributes || {}).forEach(function (name) {
      node.setAttribute(name, String(attributes[name]));
    });
    return node;
  }

  function formatDbm(value) {
    if (value === null || value === undefined) {
      return "-";
    }
    return Number.isInteger(value) ? String(value) : Number(value).toFixed(1);
  }

  function formatTime(value) {
    return value ? value.replace("T", " ").slice(0, 19) : "-";
  }

  function showStatus(message, isError) {
    if (!status) {
      return;
    }
    status.textContent = message;
    status.hidden = false;
    status.classList.toggle("is-error", Boolean(isError));
  }

  function hideStatus() {
    if (status) {
      status.hidden = true;
    }
  }

  function classify(value, thresholds) {
    if (value >= thresholds.excellent_min) {
      return "excellent";
    }
    if (value >= thresholds.good_min) {
      return "good";
    }
    if (value >= thresholds.fair_min) {
      return "fair";
    }
    if (value >= thresholds.weak_min) {
      return "weak";
    }
    return "dead_zone";
  }

  function sample(items, limit) {
    if (items.length <= limit) {
      return items;
    }
    var result = [];
    var step = items.length / limit;
    for (var i = 0; i < limit; i += 1) {
      result.push(items[Math.min(items.length - 1, Math.floor(i * step))]);
    }
    return result;
  }

  function idw(nx, ny, points) {
    var weighted = 0;
    var total = 0;
    for (var i = 0; i < points.length; i += 1) {
      var point = points[i];
      var dx = nx - point.norm_x;
      var dy = ny - point.norm_y;
      var distanceSq = dx * dx + dy * dy;
      if (distanceSq < 1e-9) {
        return point.avg_dbm;
      }
      var weight = 1 / distanceSq;
      weighted += weight * point.avg_dbm;
      total += weight;
    }
    return total ? weighted / total : -100;
  }

  /* ---- Drawing ----------------------------------------------------------- */

  function drawHeat() {
    if (!payload || !canvas) {
      return;
    }
    canvas.hidden = !heatVisible;
    if (!heatVisible) {
      return;
    }

    var points = payload.points || [];
    var width = Math.min(naturalWidth, 1200);
    var height = Math.max(1, Math.round(width * naturalHeight / naturalWidth));
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    var context = canvas.getContext("2d");
    context.clearRect(0, 0, width, height);
    if (!points.length) {
      return;
    }

    var heatPoints = sample(points, MAX_HEAT_POINTS);
    var columns = Math.min(130, Math.max(30, Math.round(width / 9)));
    var rows = Math.max(20, Math.round(columns * height / width));
    var cellWidth = width / columns;
    var cellHeight = height / rows;
    var thresholds = payload.thresholds;

    for (var row = 0; row < rows; row += 1) {
      for (var column = 0; column < columns; column += 1) {
        var nx = (column + 0.5) / columns;
        var ny = (row + 0.5) / rows;
        var estimate = idw(nx, ny, heatPoints);
        var category = classify(estimate, thresholds);
        var color = payload.categories[category].color;
        context.globalAlpha = estimate < threshold ? 0.62 : 0.28;
        context.fillStyle = color;
        context.fillRect(
          Math.floor(column * cellWidth),
          Math.floor(row * cellHeight),
          Math.ceil(cellWidth) + 1,
          Math.ceil(cellHeight) + 1
        );
      }
    }
    context.globalAlpha = 1;
  }

  function drawRouter() {
    var router = payload.floorplan.router;
    if (!router) {
      return;
    }
    var group = svgNode("g", {
      "class": "map-router",
      transform:
        "translate(" + router.x * naturalWidth + "," + router.y * naturalHeight + ")",
    });
    group.appendChild(svgNode("circle", { r: 16, "class": "map-router__dot" }));
    var label = svgNode("text", {
      "class": "map-router__label",
      x: 22,
      y: 5,
    });
    label.textContent = "Router / AP";
    group.appendChild(label);
    svg.appendChild(group);
  }

  function drawPoints() {
    if (!payload) {
      return;
    }
    svg.replaceChildren();
    svg.classList.toggle("is-placing-router", routerMode);
    svg.appendChild(
      svgNode("rect", {
        x: 0,
        y: 0,
        width: naturalWidth,
        height: naturalHeight,
        fill: "transparent",
        "class": "map-hit-area",
      })
    );

    if (pointsVisible) {
      var points = payload.points || [];
      var showValues = points.length <= 200;
      points.forEach(function (point) {
        var info = payload.categories[point.category];
        var group = svgNode("g", {
          "class": "map-point" +
            (point.avg_dbm < threshold ? " is-below-threshold" : "") +
            (point.key === selectedKey ? " is-selected" : ""),
          transform:
            "translate(" + point.norm_x * naturalWidth + "," +
            point.norm_y * naturalHeight + ")",
          tabindex: 0,
          role: "button",
          "aria-label":
            point.label + ": " + info.label + ", average " +
            formatDbm(point.avg_dbm) + " dBm",
        });
        group.appendChild(
          svgNode("circle", {
            r: 11,
            fill: info.color,
            "class": "map-point__dot",
          })
        );
        var title = svgNode("title");
        title.textContent =
          point.label + ": " + formatDbm(point.avg_dbm) + " dBm (" +
          point.count + " measurement" + (point.count === 1 ? "" : "s") + ")";
        group.appendChild(title);

        if (showValues) {
          var text = svgNode("text", {
            "class": "map-point__value",
            x: 0,
            y: -17,
            "text-anchor": "middle",
          });
          text.textContent = formatDbm(point.avg_dbm);
          group.appendChild(text);
        }

        group.addEventListener("click", function (event) {
          event.stopPropagation();
          selectPoint(point);
        });
        group.addEventListener("keydown", function (event) {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            event.stopPropagation();
            selectPoint(point);
          }
        });
        svg.appendChild(group);
      });
    }

    if (pendingPoint) {
      var pending = svgNode("g", {
        "class": "map-point map-point--pending",
        transform:
          "translate(" + pendingPoint.norm_x * naturalWidth + "," +
          pendingPoint.norm_y * naturalHeight + ")",
      });
      pending.appendChild(svgNode("circle", { r: 12, "class": "map-point__pending" }));
      svg.appendChild(pending);
    }

    drawRouter();
  }

  /* ---- Details and recording forms -------------------------------------- */

  function hiddenInput(name, value) {
    var input = document.createElement("input");
    input.type = "hidden";
    input.name = name;
    input.value = value;
    return input;
  }

  function recordForm(normX, normY) {
    var form = el("form", "measure-form");
    form.method = "post";
    form.action = measureUrl;
    form.appendChild(hiddenInput("csrf_token", csrfToken));
    form.appendChild(hiddenInput("survey_id", surveyId));
    form.appendChild(hiddenInput("norm_x", Number(normX).toFixed(6)));
    form.appendChild(hiddenInput("norm_y", Number(normY).toFixed(6)));
    if (targetSsid) {
      form.appendChild(hiddenInput("target_ssid", targetSsid));
    }
    if (targetBssid) {
      form.appendChild(hiddenInput("target_bssid", targetBssid));
    }
    var button = el(
      "button",
      "btn btn--primary btn--block",
      "Record live measurement here"
    );
    button.type = "submit";
    form.appendChild(button);
    form.appendChild(
      el(
        "p",
        "field-hint",
        "The Wi-Fi reading is taken from this computer when you press the button."
      )
    );
    return form;
  }

  function positionText(normX, normY) {
    var widthM = payload.floorplan.width_m;
    var heightM = payload.floorplan.height_m;
    if (widthM && heightM) {
      return (
        (normX * widthM).toFixed(1) + " m, " + (normY * heightM).toFixed(1) + " m"
      );
    }
    return (normX * 100).toFixed(1) + "%, " + (normY * 100).toFixed(1) + "%";
  }

  function selectPoint(point) {
    selectedKey = point.key;
    pendingPoint = null;
    drawPoints();
    var info = payload.categories[point.category];
    details.replaceChildren();
    details.appendChild(el("h2", "card__title", point.label));

    var summary = el("div", "cell-summary");
    summary.appendChild(
      el("span", "cell-summary__value", formatDbm(point.avg_dbm) + " dBm")
    );
    var badge = el("span", "badge", info.label);
    badge.style.backgroundColor = info.color;
    badge.style.color = info.text_color;
    summary.appendChild(badge);
    details.appendChild(summary);

    details.appendChild(el("p", "muted", info.description));
    details.appendChild(
      el(
        "p",
        "muted",
        point.count + (point.count === 1 ? " measurement" : " measurements") +
          " · strongest " + formatDbm(point.max_dbm) + " dBm" +
          " · weakest " + formatDbm(point.min_dbm) + " dBm"
      )
    );
    details.appendChild(
      el(
        "p",
        "muted",
        "Normalized position: " + Number(point.norm_x).toFixed(4) + ", " +
          Number(point.norm_y).toFixed(4)
      )
    );

    var list = el("ol", "measurement-list");
    point.measurements.forEach(function (measurement) {
      var item = el("li", "measurement-list__item");
      item.appendChild(el("p", "measurement-list__time", formatTime(measurement.timestamp)));
      item.appendChild(
        el(
          "p",
          "measurement-list__network",
          (measurement.ssid || "Hidden network") +
            (measurement.bssid ? " · " + measurement.bssid : "")
        )
      );
      var signal = el("p", "measurement-list__signal");
      signal.appendChild(
        document.createTextNode(formatDbm(measurement.signal_dbm) + " dBm ")
      );
      signal.appendChild(
        el(
          "span",
          "source source--" +
            (measurement.signal_dbm_estimated ? "estimated" : "measured"),
          measurement.signal_dbm_estimated ? "estimated" : "measured"
        )
      );
      if (measurement.channel !== null && measurement.channel !== undefined) {
        signal.appendChild(
          document.createTextNode(" · channel " + measurement.channel)
        );
      }
      item.appendChild(signal);
      list.appendChild(item);
    });
    details.appendChild(list);
    details.appendChild(recordForm(point.norm_x, point.norm_y));
  }

  function showPendingPoint(normX, normY) {
    selectedKey = null;
    pendingPoint = { norm_x: normX, norm_y: normY };
    drawPoints();
    details.replaceChildren();
    details.appendChild(el("h2", "card__title", "New measurement point"));
    details.appendChild(
      el(
        "p",
        "muted",
        "Position: " + positionText(normX, normY) +
          " (normalized " + normX.toFixed(4) + ", " + normY.toFixed(4) + ")."
      )
    );
    details.appendChild(
      el(
        "p",
        "muted",
        "This point is not stored until you record a live Wi-Fi measurement."
      )
    );
    details.appendChild(recordForm(normX, normY));
  }

  /* ---- Router placement -------------------------------------------------- */

  function setRouterMode(enabled) {
    routerMode = enabled;
    if (routerButton) {
      routerButton.classList.toggle("is-active", enabled);
      routerButton.setAttribute("aria-pressed", String(enabled));
    }
    if (enabled) {
      showStatus("Click the floor plan to place the router/access-point marker.", false);
    } else {
      hideStatus();
    }
    drawPoints();
  }

  function saveRouter(normX, normY) {
    var body = normX === null ? { clear: true } : { norm_x: normX, norm_y: normY };
    fetch(routerUrl, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
        "X-CSRF-Token": csrfToken,
      },
      body: JSON.stringify(body),
    })
      .then(function (response) {
        return response.json().then(function (data) {
          if (!response.ok) {
            throw new Error(data.error || "The router position could not be saved.");
          }
          return data;
        });
      })
      .then(function (data) {
        payload.floorplan.router = data.router;
        setRouterMode(false);
        drawPoints();
        showStatus("Router/access-point marker saved.", false);
        window.setTimeout(hideStatus, 2500);
      })
      .catch(function (error) {
        showStatus(error.message || "The router position could not be saved.", true);
      });
  }

  /* ---- Map clicks -------------------------------------------------------- */

  function mapCoordinates(event) {
    var rect = image.getBoundingClientRect();
    if (!rect.width || !rect.height) {
      return null;
    }
    var nx = (event.clientX - rect.left) / rect.width;
    var ny = (event.clientY - rect.top) / rect.height;
    if (nx < 0 || nx > 1 || ny < 0 || ny > 1) {
      return null;
    }
    return { norm_x: nx, norm_y: ny };
  }

  function onMapClick(event) {
    if (!payload) {
      return;
    }
    var point = mapCoordinates(event);
    if (!point) {
      return;
    }
    if (routerMode) {
      saveRouter(point.norm_x, point.norm_y);
      return;
    }
    showPendingPoint(point.norm_x, point.norm_y);
  }

  /* ---- Controls ---------------------------------------------------------- */

  function scheduleHeat() {
    if (heatFrame) {
      window.cancelAnimationFrame(heatFrame);
    }
    heatFrame = window.requestAnimationFrame(function () {
      heatFrame = null;
      drawHeat();
      drawPoints();
    });
  }

  if (heatToggle) {
    heatToggle.addEventListener("change", function () {
      heatVisible = heatToggle.checked;
      drawHeat();
    });
  }
  if (pointsToggle) {
    pointsToggle.addEventListener("change", function () {
      pointsVisible = pointsToggle.checked;
      drawPoints();
    });
  }
  if (thresholdSlider) {
    thresholdSlider.addEventListener("input", function () {
      threshold = Number(thresholdSlider.value);
      if (thresholdOutput) {
        thresholdOutput.textContent = String(threshold);
      }
      scheduleHeat();
    });
  }
  if (routerButton) {
    routerButton.addEventListener("click", function () {
      setRouterMode(!routerMode);
    });
  }
  if (routerClear) {
    routerClear.addEventListener("click", function () {
      setRouterMode(false);
      saveRouter(null, null);
    });
  }
  svg.addEventListener("click", onMapClick);

  /* ---- Start ------------------------------------------------------------- */

  function initialize() {
    if (!payload) {
      return;
    }
    naturalWidth = image.naturalWidth || 1000;
    naturalHeight = image.naturalHeight || 700;
    svg.setAttribute("viewBox", "0 0 " + naturalWidth + " " + naturalHeight);
    svg.setAttribute("preserveAspectRatio", "none");
    image.hidden = false;
    svg.hidden = false;
    canvas.hidden = false;
    hideStatus();
    drawHeat();
    drawPoints();

    if (initialPoint) {
      var parts = initialPoint.split(",").map(Number);
      if (
        parts.length === 2 &&
        parts[0] >= 0 && parts[0] <= 1 &&
        parts[1] >= 0 && parts[1] <= 1
      ) {
        showPendingPoint(parts[0], parts[1]);
      }
    }
  }

  fetch(dataUrl, { headers: { Accept: "application/json" } })
    .then(function (response) {
      if (!response.ok) {
        throw new Error("The floor-plan data could not be loaded (HTTP " + response.status + ").");
      }
      return response.json();
    })
    .then(function (data) {
      payload = data;
      if (image.complete) {
        if (image.naturalWidth) {
          initialize();
        } else {
          showStatus("The floor-plan image could not be loaded.", true);
        }
      } else {
        image.addEventListener("load", initialize);
        image.addEventListener("error", function () {
          showStatus("The floor-plan image could not be loaded.", true);
        });
      }
    })
    .catch(function (error) {
      showStatus(error.message || "The floor-plan map could not be loaded.", true);
    });
})();
