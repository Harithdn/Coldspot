/* Chart.js visualisations for the signal-history page. */
(function () {
  "use strict";

  var dataNode = document.getElementById("history-chart-data");
  if (!dataNode || typeof Chart === "undefined") {
    return;
  }

  var data = JSON.parse(dataNode.textContent);
  var colors = {};
  (data.categoryKeys || []).forEach(function (key, index) {
    colors[key] = (data.colors || [])[index];
  });

  var gridColor = "rgba(107, 114, 128, 0.18)";
  var textColor = "#4b5563";

  function lineOptions(yTitle) {
    return {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: "nearest", intersect: false },
      plugins: {
        legend: { labels: { color: textColor } },
        tooltip: {
          callbacks: {
            label: function (context) {
              var value = context.parsed.y;
              return context.dataset.label + ": " + Number(value).toFixed(1) + " dBm";
            },
          },
        },
      },
      scales: {
        x: {
          ticks: { color: textColor, maxTicksLimit: 10, maxRotation: 0 },
          grid: { color: gridColor },
        },
        y: {
          title: { display: true, text: yTitle, color: textColor },
          ticks: { color: textColor },
          grid: { color: gridColor },
        },
      },
    };
  }

  function pointColors(categories) {
    return (categories || []).map(function (category) {
      return colors[category] || "#2563eb";
    });
  }

  var timeCanvas = document.querySelector("[data-history-chart]");
  if (timeCanvas && data.series && data.series.values.length) {
    new Chart(timeCanvas, {
      type: "line",
      data: {
        labels: data.series.labels,
        datasets: [
          {
            label: "Signal strength",
            data: data.series.values,
            borderColor: "#2563eb",
            backgroundColor: "rgba(37, 99, 235, 0.12)",
            pointBackgroundColor: pointColors(data.series.categories),
            pointBorderColor: "#ffffff",
            pointRadius: 3,
            pointHoverRadius: 5,
            borderWidth: 2,
            tension: 0.2,
            fill: true,
          },
        ],
      },
      options: lineOptions("Signal strength (dBm)"),
    });
  }

  var locationCanvas = document.querySelector("[data-location-chart]");
  if (locationCanvas && data.locationSeries && data.locationSeries.values.length) {
    new Chart(locationCanvas, {
      type: "line",
      data: {
        labels: data.locationSeries.labels,
        datasets: [
          {
            label: "Location signal",
            data: data.locationSeries.values,
            borderColor: "#0f766e",
            backgroundColor: "rgba(15, 118, 110, 0.12)",
            pointBackgroundColor: pointColors(data.locationSeries.categories),
            pointBorderColor: "#ffffff",
            pointRadius: 3,
            borderWidth: 2,
            tension: 0.2,
            fill: true,
          },
        ],
      },
      options: lineOptions("Signal strength (dBm)"),
    });
  }

  var periodCanvas = document.querySelector("[data-period-chart]");
  if (periodCanvas && data.periodComparison) {
    var periodColors = ["#2563eb", "#c2410c"];
    var datasets = data.periodComparison.periods.map(function (period, index) {
      return {
        label:
          period.label +
          (period.statistics
            ? " (avg " + Number(period.statistics.avg_dbm).toFixed(1) + " dBm)"
            : ""),
        data: period.points,
        borderColor: periodColors[index % periodColors.length],
        backgroundColor: periodColors[index % periodColors.length],
        pointRadius: 3,
        borderWidth: 2,
        tension: 0.2,
        fill: false,
      };
    });
    var options = lineOptions("Signal strength (dBm)");
    options.scales.x = {
      type: "linear",
      title: {
        display: true,
        text: "Reading number within the period",
        color: textColor,
      },
      ticks: { color: textColor, precision: 0 },
      grid: { color: gridColor },
    };
    new Chart(periodCanvas, {
      type: "line",
      data: { datasets: datasets },
      options: options,
    });
  }
})();
