/* Isolated Overview interaction: no writes, forecasts or inferred zero-sales days. */
'use strict';
(() => {/* Process this overview filters and charts callback. */
  const root = document.querySelector('.overview');
  if (!root) return;
  document.querySelectorAll('.ov-menu,.ov-freshness').forEach(menu => {/* Apply this step to each matching item. */
    menu.addEventListener('toggle', () => {/* Keep open menus and panels in sync. */
      if (menu.open) document.querySelectorAll('.ov-menu[open],.ov-freshness[open]').forEach(other => {/* Keep open menus and panels in sync. */ if (other !== menu) other.open = false; });
    });
    menu.addEventListener('keydown', event => {/* Handle keyboard input for this control. */
      if (event.key === 'Escape') { menu.open = false; menu.querySelector('summary').focus(); }
    });
  });
  document.addEventListener('click', event => {/* Handle the selected action. */
    document.querySelectorAll('.ov-menu[open],.ov-freshness[open]').forEach(menu => {/* Handle the selected action. */ if (!menu.contains(event.target)) menu.open = false; });
  });
  root.querySelectorAll('[data-products-mode]').forEach(button =>/* Apply this step to the item. */ button.addEventListener('click', () => {/* Handle the selected action. */
    const mode = button.dataset.productsMode;
    root.querySelectorAll('[data-products-mode]').forEach(other =>/* Apply this step to the item. */ other.setAttribute('aria-pressed', String(other === button)));
    document.getElementById('ov-products-fast').hidden = mode !== 'fast';
    document.getElementById('ov-products-slow').hidden = mode !== 'slow';
    const scope = document.getElementById('ov-product-scope');
    scope.textContent = scope.dataset[mode + 'Scope'];
    const link = document.getElementById('ov-products-all');
    const url = new URL(link.href);
    url.hash = mode === 'slow' ? 'slow-moving' : '';
    link.href = url.href;
  }));
  const canvas = document.getElementById('overview-sales-chart');
  if (!canvas || !window.Chart) return;
  const data = JSON.parse(document.getElementById('overview-chart-data').textContent);
  let mode = data.revenue ? 'revenue' : 'units';
  const money = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 2 });
  Chart.defaults.font.family = 'Inter, system-ui, -apple-system, "Segoe UI", sans-serif';
  const chart = new Chart(canvas, {
    type: 'bar',
    data: { labels: data.dates, datasets: [{ data: data[mode], backgroundColor: '#477b57', hoverBackgroundColor: '#265d3d', borderRadius: 3, maxBarThickness: 28 }] },
    options: {
      maintainAspectRatio: false, animation: false,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: { backgroundColor: '#233b2c', padding: 12, displayColors: false,
          callbacks: { label: context =>/* Compute this value for the current item. */ mode === 'revenue' ? money.format(context.parsed.y) + ' recorded revenue' : context.parsed.y + ' units recorded as sold',
            afterLabel: context =>/* Compute this value for the current item. */ data.status[context.dataIndex] } }
      },
      scales: {
        x: { grid: { display: false }, ticks: { maxTicksLimit: 6, maxRotation: 0, color: '#5d6a61', font: { size: 11 }, callback: value =>/* Compute this value for the current item. */ data.dates[value].replace(/, \d{4}$/, '') } },
        y: { beginAtZero: true, title: { display: true, text: mode === 'revenue' ? 'Revenue (USD)' : 'Units recorded as sold' }, grid: { color: '#eef1e9' }, ticks: { color: '#5d6a61', precision: mode === 'units' ? 0 : 2, callback: value =>/* Compute this value for the current item. */ mode === 'revenue' ? money.format(value) : value } }
      }
    }
  });
  root.querySelectorAll('[data-chart-mode]').forEach(button =>/* Apply this step to the item. */ button.addEventListener('click', () => {/* Handle the selected action. */
    mode = button.dataset.chartMode;
    root.querySelectorAll('[data-chart-mode]').forEach(other =>/* Apply this step to the item. */ other.setAttribute('aria-pressed', String(other === button)));
    chart.data.datasets[0].data = data[mode];
    chart.options.scales.y.title.text = mode === 'revenue' ? 'Revenue (USD)' : 'Units recorded as sold';
    chart.options.scales.y.ticks.precision = mode === 'units' ? 0 : 2;
    chart.update();
  }));
})();
