/* Interactive grid heatmap.

   The server provides the grid data as JSON; this script draws it as SVG,
   lets the user select a cell and shows that cell's measurements. */
(function () {
  "use strict";

  var SVG_NS = "http://www.w3.org/2000/svg";
  var CELL = 76; // cell size in SVG units
  var GAP = 6;
  var MARGIN_LEFT = 40; // space for the "Y1, Y2, ..." row labels
  var MARGIN_TOP = 30; // space for the "X1, X2, ..." column labels
  var PADDING = 6;
  var FLUID_MAX_WIDTH = 640; // smaller grids scale down instead of scrolling

  var container = document.querySelector("[data-heatmap]");
  if (!container) {
    return;
  }

  var svg = container.querySelector("[data-heatmap-svg]");
  var status = container.querySelector("[data-heatmap-status]");
  var details = document.querySelector("[data-cell-details]");
  var dataUrl = container.getAttribute("data-heatmap-url");
  var measureUrl = container.getAttribute("data-measure-url");
  var initialCell = container.getAttribute("data-initial-cell");
  var toggleValues = document.querySelector("[data-toggle-values]");
  var thresholdSlider = document.querySelector("[data-grid-threshold]");
  var thresholdOutput = document.querySelector("[data-threshold-value]");

  var payload = null;
  var cellsByKey = {};

  /* ---- Small helpers ----------------------------------------------------- */

  function createSvg(tag, attributes) {
    var node = document.createElementNS(SVG_NS, tag);
    Object.keys(attributes || {}).forEach(function (name) {
      node.setAttribute(name, String(attributes[name]));
    });
    return node;
  }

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

  function formatDbm(value) {
    return Number.isInteger(value) ? String(value) : value.toFixed(1);
  }

  function formatTime(value) {
    return value ? value.replace("T", " ").slice(0, 19) : "-";
  }

  function keyFor(x, y) {
    return x + "," + y;
  }

  function cellNode(x, y) {
    return svg.querySelector('.cell[data-x="' + x + '"][data-y="' + y + '"]');
  }

  function originOf(x, y) {
    return {
      left: MARGIN_LEFT + (x - 1) * (CELL + GAP),
      top: MARGIN_TOP + (y - 1) * (CELL + GAP),
    };
  }

  function showStatus(message, isError) {
    status.textContent = message;
    status.hidden = false;
    status.classList.toggle("is-error", Boolean(isError));
  }

  /* ---- Drawing ----------------------------------------------------------- */

  function buildDefs() {
    var defs = createSvg("defs");
    var pattern = createSvg("pattern", {
      id: "dead-hatch",
      width: 8,
      height: 8,
      patternUnits: "userSpaceOnUse",
      patternTransform: "rotate(45)",
    });
    pattern.appendChild(
      createSvg("line", {
        x1: 0,
        y1: 0,
        x2: 0,
        y2: 8,
        stroke: "rgba(255, 255, 255, 0.55)",
        "stroke-width": 3,
      })
    );
    defs.appendChild(pattern);
    return defs;
  }

  function describeCell(cell, info) {
    var position = "Cell X " + cell.x + ", Y " + cell.y;
    if (!info) {
      return position + ": no measurements";
    }
    return (
      position + ": " + info.label + ", average " + formatDbm(cell.avg_dbm) +
      " dBm from " + cell.count + (cell.count === 1 ? " measurement" : " measurements")
    );
  }

  function buildCell(cell) {
    var info = cell.category ? payload.categories[cell.category] : null;
    var origin = originOf(cell.x, cell.y);
    var centerX = origin.left + CELL / 2;

    var group = createSvg("g", {
      "class": "cell " + (info ? "cell--" + cell.category : "cell--empty"),
      "data-x": cell.x,
      "data-y": cell.y,
      tabindex: 0,
      role: "button",
      "aria-label": describeCell(cell, info),
    });

    var rect = createSvg("rect", {
      x: origin.left,
      y: origin.top,
      width: CELL,
      height: CELL,
      rx: 8,
    });
    if (info) {
      rect.setAttribute("fill", info.color);
    }
    group.appendChild(rect);

    if (info && cell.category === "dead_zone") {
      group.appendChild(
        createSvg("rect", {
          x: origin.left,
          y: origin.top,
          width: CELL,
          height: CELL,
          rx: 8,
          "class": "cell__hatch",
          fill: "url(#dead-hatch)",
        })
      );
    }

    var valueText = createSvg("text", {
      "class": "cell__value",
      x: centerX,
      y: origin.top + CELL / 2 + (cell.count > 1 ? -7 : 0),
    });
    if (info) {
      valueText.setAttribute("fill", info.text_color);
      valueText.textContent = formatDbm(cell.avg_dbm);
    } else {
      valueText.textContent = "–";
    }
    group.appendChild(valueText);

    if (cell.count > 1) {
      var countText = createSvg("text", {
        "class": "cell__count",
        x: centerX,
        y: origin.top + CELL - 14,
        fill: info.text_color,
      });
      countText.textContent = cell.count + " readings";
      group.appendChild(countText);
    }

    /* Category label shown inside the cell while it is selected. */
    var labelText = createSvg("text", {
      "class": "cell__label",
      x: centerX,
      y: origin.top + CELL - 14,
    });
    if (info) {
      labelText.setAttribute("fill", info.text_color);
      labelText.textContent = info.label;
    } else {
      labelText.textContent = "Empty";
    }
    group.appendChild(labelText);

    group.addEventListener("click", function () {
      select(cell.x, cell.y, false);
    });
    group.addEventListener("keydown", function (event) {
      onCellKeydown(event, cell);
    });
    return group;
  }

  function render() {
    var survey = payload.survey;
    var step = CELL + GAP;
    var width = survey.grid_width;
    var height = survey.grid_height;
    var svgWidth = MARGIN_LEFT + width * step - GAP + PADDING;
    var svgHeight = MARGIN_TOP + height * step - GAP + PADDING;

    svg.setAttribute("viewBox", "0 0 " + svgWidth + " " + svgHeight);
    svg.setAttribute("width", svgWidth);
    svg.setAttribute("height", svgHeight);
    svg.classList.toggle("is-fluid", svgWidth <= FLUID_MAX_WIDTH);
    svg.replaceChildren();
    svg.appendChild(buildDefs());

    var x;
    var y;
    for (x = 1; x <= width; x += 1) {
      var column = createSvg("text", {
        "class": "axis-label",
        x: MARGIN_LEFT + (x - 1) * step + CELL / 2,
        y: MARGIN_TOP - 10,
      });
      column.textContent = "X" + x;
      svg.appendChild(column);
    }
    for (y = 1; y <= height; y += 1) {
      var row = createSvg("text", {
        "class": "axis-label axis-label--row",
        x: MARGIN_LEFT - 10,
        y: MARGIN_TOP + (y - 1) * step + CELL / 2,
      });
      row.textContent = "Y" + y;
      svg.appendChild(row);
    }

    cellsByKey = {};
    payload.cells.forEach(function (cell) {
      cellsByKey[keyFor(cell.x, cell.y)] = cell;
      svg.appendChild(buildCell(cell));
    });

    if (
        survey.router_x !== null && survey.router_x !== undefined &&
        survey.router_y !== null && survey.router_y !== undefined
      ) {
      var routerX = MARGIN_LEFT + survey.router_x * (width * step - GAP);
      var routerY = MARGIN_TOP + survey.router_y * (height * step - GAP);
      var router = createSvg("g", {
        "class": "map-router",
        transform: "translate(" + routerX + "," + routerY + ")",
      });
      router.appendChild(createSvg("circle", { r: 14, "class": "map-router__dot" }));
      var routerLabel = createSvg("text", {
        "class": "map-router__label",
        x: 20,
        y: 5,
      });
      routerLabel.textContent = "Router / AP";
      router.appendChild(routerLabel);
      svg.appendChild(router);
    }

    svg.removeAttribute("hidden");
    status.hidden = true;
  }

  /* ---- Selection and details --------------------------------------------- */

  function select(x, y, moveFocus) {
    var cell = cellsByKey[keyFor(x, y)];
    var node = cellNode(x, y);
    if (!cell || !node) {
      return;
    }

    svg.querySelectorAll(".cell.is-selected").forEach(function (other) {
      other.classList.remove("is-selected");
    });
    node.classList.add("is-selected");
    renderDetails(cell);

    if (moveFocus && typeof node.focus === "function") {
      node.focus();
    }
  }

  function onCellKeydown(event, cell) {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      select(cell.x, cell.y, false);
      return;
    }

    var moves = {
      ArrowLeft: [-1, 0],
      ArrowRight: [1, 0],
      ArrowUp: [0, -1],
      ArrowDown: [0, 1],
    };
    var move = moves[event.key];
    if (!move) {
      return;
    }
    event.preventDefault();
    var target = cellsByKey[keyFor(cell.x + move[0], cell.y + move[1])];
    if (target) {
      select(target.x, target.y, true);
    }
  }

  function recordLink(cell) {
    var link = el("a", "btn btn--ghost btn--small", "Record a measurement here");
    link.href = measureUrl + "?survey_id=" + payload.survey.id + "&x=" + cell.x + "&y=" + cell.y;
    return link;
  }

  function renderDetails(cell) {
    var info = cell.category ? payload.categories[cell.category] : null;
    details.replaceChildren();
    details.appendChild(el("h2", "card__title", "Cell (" + cell.x + ", " + cell.y + ")"));

    if (!info) {
      details.appendChild(
        el("p", "muted", "No measurements have been recorded in this cell yet.")
      );
      details.appendChild(recordLink(cell));
      return;
    }

    var summary = el("div", "cell-summary");
    summary.appendChild(el("span", "cell-summary__value", formatDbm(cell.avg_dbm) + " dBm"));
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
        cell.count + (cell.count === 1 ? " measurement" : " measurements") +
          " · strongest " + formatDbm(cell.max_dbm) + " dBm" +
          " · weakest " + formatDbm(cell.min_dbm) + " dBm"
      )
    );

    var list = el("ol", "measurement-list");
    cell.measurements.forEach(function (measurement) {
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

      var signalLine = el("p", "measurement-list__signal");
      signalLine.appendChild(
        document.createTextNode(formatDbm(measurement.signal_dbm) + " dBm ")
      );
      signalLine.appendChild(
        el(
          "span",
          "source source--" + (measurement.signal_dbm_estimated ? "estimated" : "measured"),
          measurement.signal_dbm_estimated ? "estimated" : "measured"
        )
      );
      if (measurement.signal_percent !== null && measurement.signal_percent !== undefined) {
        signalLine.appendChild(document.createTextNode(" · " + measurement.signal_percent + "%"));
      }
      if (measurement.channel !== null && measurement.channel !== undefined) {
        signalLine.appendChild(document.createTextNode(" · channel " + measurement.channel));
      }
      item.appendChild(signalLine);

      item.appendChild(
        el(
          "p",
          "measurement-list__network",
          "IP " + (measurement.ip_address || "not available") +
            " · gateway " + (measurement.gateway || "not available")
        )
      );
      list.appendChild(item);
    });
    details.appendChild(list);
    details.appendChild(recordLink(cell));
  }

  /* ---- Dead-zone / weak-cell tables -------------------------------------- */

  function bindHighlightRows() {
    document.querySelectorAll("[data-highlight-cells]").forEach(function (row) {
      var activate = function () {
        var cells = row
          .getAttribute("data-highlight-cells")
          .split(";")
          .map(function (pair) {
            return pair.split(",").map(Number);
          });

        svg.querySelectorAll(".cell.is-highlighted").forEach(function (other) {
          other.classList.remove("is-highlighted");
        });
        cells.forEach(function (coords) {
          var node = cellNode(coords[0], coords[1]);
          if (node) {
            node.classList.add("is-highlighted");
          }
        });
        if (cells.length) {
          select(cells[0][0], cells[0][1], false);
          container.scrollIntoView({ behavior: "smooth", block: "nearest" });
        }
      };

      row.addEventListener("click", activate);
      row.addEventListener("keydown", function (event) {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          activate();
        }
      });
    });
  }

  /* ---- View controls ------------------------------------------------------ */

  function applyViewOptions() {
    if (toggleValues) {
      svg.classList.toggle("hide-values", !toggleValues.checked);
    }
    if (thresholdSlider) {
      var threshold = Number(thresholdSlider.value);
      if (thresholdOutput) {
        thresholdOutput.textContent = String(threshold);
      }
      Object.keys(cellsByKey).forEach(function (key) {
        var cell = cellsByKey[key];
        var node = cellNode(cell.x, cell.y);
        if (!node) {
          return;
        }
        var below = cell.avg_dbm !== null && cell.avg_dbm < threshold;
        node.classList.toggle("is-below-threshold", below);
      });
    }
  }

  if (toggleValues) {
    toggleValues.addEventListener("change", applyViewOptions);
  }
  if (thresholdSlider) {
    thresholdSlider.addEventListener("input", applyViewOptions);
  }

  /* ---- Start ------------------------------------------------------------- */

  fetch(dataUrl, { headers: { Accept: "application/json" } })
    .then(function (response) {
      if (!response.ok) {
        throw new Error("The heatmap data could not be loaded (HTTP " + response.status + ").");
      }
      return response.json();
    })
    .then(function (data) {
      payload = data;
      render();
      bindHighlightRows();
      applyViewOptions();

      if (initialCell) {
        var coords = initialCell.split(",").map(Number);
        select(coords[0], coords[1], false);
      }
    })
    .catch(function (error) {
      showStatus(error.message || "The heatmap could not be loaded.", true);
    });
})();
