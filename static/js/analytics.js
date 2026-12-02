/* Chart.js visualisations for the coverage-analytics page. */
(function () {
  "use strict";

  var dataNode = document.getElementById("analytics-chart-data");
  if (!dataNode || typeof Chart === "undefined") {
    return;
  }
  var data = JSON.parse(dataNode.textContent).distribution;
  var textColor = "#4b5563";
  var gridColor = "rgba(107, 114, 128, 0.18)";

  var distributionCanvas = document.querySelector("[data-distribution-chart]");
  if (distributionCanvas) {
    new Chart(distributionCanvas, {
      type: "doughnut",
      data: {
        labels: data.labels,
        datasets: [
          {
            data: data.counts,
            backgroundColor: data.colors,
            borderColor: "#ffffff",
            borderWidth: 2,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { position: "bottom", labels: { color: textColor } },
          tooltip: {
            callbacks: {
              label: function (context) {
                var total = context.dataset.data.reduce(function (sum, value) {
                  return sum + value;
                }, 0);
                var value = context.parsed;
                var percent = total ? (value / total) * 100 : 0;
                return context.label + ": " + value + " (" + percent.toFixed(1) + "%)";
              },
            },
          },
        },
      },
    });
  }

  var qualityCanvas = document.querySelector("[data-quality-chart]");
  if (qualityCanvas) {
    new Chart(qualityCanvas, {
      type: "bar",
      data: {
        labels: data.labels,
        datasets: [
          {
            label: "Measured locations",
            data: data.percentages,
            backgroundColor: data.colors,
            borderColor: data.colors,
            borderWidth: 1,
          },
        ],
      },
      options: {
        indexAxis: "y",
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: function (context) {
                return Number(context.parsed.x).toFixed(1) + "% of measured locations";
              },
            },
          },
        },
        scales: {
          x: {
            min: 0,
            max: 100,
            title: { display: true, text: "Percentage of measured locations", color: textColor },
            ticks: { color: textColor },
            grid: { color: gridColor },
          },
          y: { ticks: { color: textColor }, grid: { color: gridColor } },
        },
      },
    });
  }
})();
