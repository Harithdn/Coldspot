/* Chart.js visualisations for the network-comparison page. */
(function () {
  "use strict";

  var dataNode = document.getElementById("network-chart-data");
  if (!dataNode || typeof Chart === "undefined") {
    return;
  }
  var data = JSON.parse(dataNode.textContent);
  var textColor = "#4b5563";
  var gridColor = "rgba(107, 114, 128, 0.18)";

  var networkCanvas = document.querySelector("[data-network-chart]");
  if (networkCanvas) {
    new Chart(networkCanvas, {
      type: "bar",
      data: {
        labels: data.labels.slice(0, 3),
        datasets: [
          {
            label: "Network A",
            data: data.first.slice(0, 3),
            backgroundColor: "rgba(37, 99, 235, 0.72)",
            borderColor: "#2563eb",
            borderWidth: 1,
          },
          {
            label: "Network B",
            data: data.second.slice(0, 3),
            backgroundColor: "rgba(194, 65, 12, 0.72)",
            borderColor: "#c2410c",
            borderWidth: 1,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { labels: { color: textColor } },
          tooltip: {
            callbacks: {
              label: function (context) {
                return context.dataset.label + ": " + Number(context.parsed.y).toFixed(1) + " dBm";
              },
            },
          },
        },
        scales: {
          x: { ticks: { color: textColor }, grid: { color: gridColor } },
          y: {
            title: { display: true, text: "Signal strength (dBm)", color: textColor },
            ticks: { color: textColor },
            grid: { color: gridColor },
          },
        },
      },
    });
  }

  var matchedCanvas = document.querySelector("[data-matched-chart]");
  if (matchedCanvas && data.matched_labels && data.matched_labels.length) {
    new Chart(matchedCanvas, {
      type: "bar",
      data: {
        labels: data.matched_labels,
        datasets: [
          {
            label: "Network A",
            data: data.matched_first,
            backgroundColor: "rgba(37, 99, 235, 0.72)",
            borderColor: "#2563eb",
            borderWidth: 1,
          },
          {
            label: "Network B",
            data: data.matched_second,
            backgroundColor: "rgba(194, 65, 12, 0.72)",
            borderColor: "#c2410c",
            borderWidth: 1,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { labels: { color: textColor } },
          tooltip: {
            callbacks: {
              label: function (context) {
                return context.dataset.label + ": " + Number(context.parsed.y).toFixed(1) + " dBm";
              },
            },
          },
        },
        scales: {
          x: {
            ticks: { color: textColor, maxRotation: 45, minRotation: 0 },
            grid: { color: gridColor },
          },
          y: {
            title: { display: true, text: "Signal strength (dBm)", color: textColor },
            ticks: { color: textColor },
            grid: { color: gridColor },
          },
        },
      },
    });
  }
})();
