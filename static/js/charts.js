(function () {
  const palette = ["#D8B56D", "#36C995", "#F5B84B", "#F16C78", "#78A9FF", "#B59AF7", "#52C3D0"];
  const dataNode = document.getElementById("dashboard-chart-data");
  let chartData = {};
  if (dataNode) {
    try {
      chartData = JSON.parse(dataNode.textContent);
    } catch (error) {
      console.error("Dashboard chart data could not be parsed.", error);
    }
  }
  const charts = {};
  const commonOptions = {
    responsive: true,
    maintainAspectRatio: false,
    animation: { duration: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 850 },
    plugins: {
      legend: { labels: { color: "#b7c1d0", usePointStyle: true, padding: 18 } },
      tooltip: { backgroundColor: "#10192A", borderColor: "rgba(216,181,109,.3)", borderWidth: 1, titleColor: "#F8F7F3", bodyColor: "#d9dfeb", padding: 12 }
    },
    scales: {
      x: { ticks: { color: "#9daabd" }, grid: { color: "rgba(255,255,255,.055)" } },
      y: { beginAtZero: true, ticks: { color: "#9daabd", precision: 0 }, grid: { color: "rgba(255,255,255,.055)" } }
    }
  };
  function line(canvas, labels, values, label, fill) {
    return new Chart(canvas, {
      type: "line",
      data: { labels, datasets: [{ label, data: values, borderColor: palette[0], backgroundColor: fill ? "rgba(216,181,109,.16)" : "rgba(216,181,109,.04)", pointBackgroundColor: palette[0], pointRadius: 3, borderWidth: 2, tension: .35, fill }] },
      options: commonOptions
    });
  }
  function bar(canvas, labels, values, label, horizontal) {
    return new Chart(canvas, {
      type: "bar",
      data: { labels, datasets: [{ label, data: values, backgroundColor: labels.map((_, index) => palette[index % palette.length]), borderRadius: 7, maxBarThickness: 30 }] },
      options: { ...commonOptions, indexAxis: horizontal ? "y" : "x", plugins: { ...commonOptions.plugins, legend: { display: false } } }
    });
  }
  function doughnut(canvas, labels, values) {
    return new Chart(canvas, {
      type: "doughnut",
      data: { labels, datasets: [{ data: values, backgroundColor: palette, borderColor: "#151F32", borderWidth: 3, hoverOffset: 8 }] },
      options: { ...commonOptions, cutout: "68%", plugins: { ...commonOptions.plugins, legend: { position: "bottom", labels: commonOptions.plugins.legend.labels } } }
    });
  }
  function radar(canvas, labels, values) {
    return new Chart(canvas, {
      type: "radar",
      data: { labels, datasets: [{ label: "Confirmed volunteers", data: values, borderColor: palette[0], backgroundColor: "rgba(216,181,109,.17)", pointBackgroundColor: palette[0], borderWidth: 2 }] },
      options: { ...commonOptions, scales: { r: { beginAtZero: true, ticks: { color: "#9daabd", backdropColor: "transparent", precision: 0 }, grid: { color: "rgba(255,255,255,.08)" }, angleLines: { color: "rgba(255,255,255,.08)" }, pointLabels: { color: "#b7c1d0" } } } }
    });
  }
  function create(id, key, kind, valueKey, label, horizontal) {
    const canvas = document.getElementById(id);
    if (!canvas || !window.Chart) return;
    const labels = chartData[key] || [];
    const values = chartData[valueKey] || [];
    if (!labels.length || !values.length) {
      canvas.closest(".chart-container").innerHTML = '<div class="chart-empty">No recorded data for this visualization.</div>';
      return;
    }
    if (kind === "line") charts[id] = line(canvas, labels, values, label, false);
    if (kind === "area") charts[id] = line(canvas, labels, values, label, true);
    if (kind === "bar") charts[id] = bar(canvas, labels, values, label, Boolean(horizontal));
    if (kind === "doughnut") charts[id] = doughnut(canvas, labels, values);
    if (kind === "radar") charts[id] = radar(canvas, labels, values);
  }
  function initialize() {
    if (!window.Chart) return;
    Chart.defaults.font.family = '"DM Sans", sans-serif';
    Chart.defaults.color = "#b7c1d0";
    create("registrationTrendChart", "labels", "line", "registrations", "Registrations");
    create("activityTrendChart", "activityLabels", "area", "activityValues", "Activity");
    create("eventParticipationChart", "eventLabels", "bar", "eventValues", "Confirmed registrations");
    create("roleDistributionChart", "roleLabels", "doughnut", "roleValues");
    create("attendanceChart", "attendanceLabels", "doughnut", "attendanceValues");
    create("capacityChart", "capacityLabels", "bar", "capacityValues", "Capacity used (%)", true);
    create("userGrowthChart", "userGrowthLabels", "area", "userGrowthValues", "New users");
    create("zoneDistributionChart", "zoneLabels", "radar", "zoneValues");
  }
  window.refreshDashboardCharts = function (freshData) {
    chartData = freshData || chartData;
    Object.keys(charts).forEach((id) => {
      const chart = charts[id];
      const mapping = {
        registrationTrendChart: ["labels", "registrations"],
        activityTrendChart: ["activityLabels", "activityValues"],
        eventParticipationChart: ["eventLabels", "eventValues"],
        roleDistributionChart: ["roleLabels", "roleValues"],
        attendanceChart: ["attendanceLabels", "attendanceValues"],
        capacityChart: ["capacityLabels", "capacityValues"],
        userGrowthChart: ["userGrowthLabels", "userGrowthValues"],
        zoneDistributionChart: ["zoneLabels", "zoneValues"]
      }[id];
      if (mapping && chartData[mapping[0]] && chartData[mapping[1]]) {
        chart.data.labels = chartData[mapping[0]];
        chart.data.datasets[0].data = chartData[mapping[1]];
        chart.update("none");
      }
    });
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", initialize);
  else initialize();
})();
