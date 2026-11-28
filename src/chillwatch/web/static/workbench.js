const byId = (id) => document.getElementById(id);
const stageLinks = [...document.querySelectorAll('[data-stage]')];
let active;
let selection = null;
let selectedRow = null;
const formatter = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 3});

function text(value) {
    if (value === null || value === undefined) return '—';
    if (typeof value === 'number') return formatter.format(value);
    if (typeof value === 'boolean') return value ? '是' : '否';
    if (Array.isArray(value)) return value.map(text).join('、');
    if (typeof value === 'object') return Object.entries(value).map(([key, item]) => `${key} ${text(item)}`).join(' · ');
    return String(value);
}

function named(tag, value, css) {
    const element = document.createElement(tag);
    if (value !== undefined) element.textContent = text(value);
    if (css) element.className = css;
    return element;
}

function tableFor(records, keys, labels, select, caption) {
    const table = named('table');
    if (caption) table.createCaption().textContent = caption;
    const header = table.createTHead().insertRow();
    keys.forEach((key) => {
        const column = named('th', labels?.[key] ?? key);
        column.scope = 'col';
        header.append(column);
    });
    const rows = table.createTBody();
    records.forEach((record) => {
        const line = rows.insertRow();
        keys.forEach((key, index) => {
            const cell = line.insertCell();
            if (index === 0 && select) {
                const button = named('button', record[key], 'record-link');
                button.type = 'button';
                button.addEventListener('click', () => select(record));
                cell.append(button);
            } else {
                cell.textContent = text(record[key]);
            }
        });
    });
    return table;
}

function renderTable(target, records, labels, select) {
    target.replaceChildren();
    if (records.length === 0) {
        target.append(named('p', '当前条件下没有记录', 'empty'));
        return;
    }
    if (labels) {
        target.append(tableFor(records, Object.keys(labels), labels, select));
        return;
    }
    const groups = new Map();
    for (const record of records) {
        const fields = Object.keys(record);
        if (!fields.length) continue;
        const signature = JSON.stringify([...fields].sort());
        if (!groups.has(signature)) groups.set(signature, {fields, records: []});
        groups.get(signature).records.push(record);
    }
    for (const group of groups.values()) {
        const caption = groups.size > 1 ? `${group.records.length} 条证据` : null;
        target.append(tableFor(group.records, group.fields, null, select, caption));
    }
}

function renderMetrics(metrics) {
    const entries = Array.isArray(metrics) ? metrics.map((item) => [item.label, item.value]) : Object.entries(metrics);
    const items = entries.map(([label, value]) => {
        const item = named('div', undefined, 'kpi');
        item.append(named('dt', label), named('dd', value));
        return item;
    });
    byId('metrics').replaceChildren(...items);
}

function renderRows() {
    const query = byId('row-filter').value.toLocaleLowerCase().trim();
    const visible = active.rows.filter((record) => Object.values(record).some((entry) => text(entry).toLocaleLowerCase().includes(query)) || !query);
    byId('row-count').textContent = `${visible.length} / ${active.rows.length} 条`;
    renderTable(byId('rows'), visible, active.columns, openRecord);
}

function openRecord(record) {
    selectedRow = record;
    selection = 'record';
    renderEvidence();
    byId('evidence-heading').focus({preventScroll:true});
    byId('evidence').scrollIntoView({block:'nearest'});
}

function renderEvidence() {
    const selected = typeof selection === 'number' ? active?.stages[selection] : null;
    stageLinks.forEach((link, index) => {
        link.setAttribute('aria-pressed', String(index === selection));
    });
    if (selection === 'record' && selectedRow) {
        byId('evidence-heading').textContent = '所选记录';
        byId('evidence-summary').textContent = '';
        const list = named('dl', undefined, 'record-details');
        Object.entries(selectedRow).forEach(([key, value]) => {
            list.append(named('dt', active.columns[key] ?? key), named('dd', value));
        });
        byId('stage-records').replaceChildren(list);
        return;
    }
    if (!selected) return;
    byId('evidence-heading').textContent = selected.title;
    byId('evidence-summary').textContent = selected.summary;
    renderTable(byId('stage-records'), selected.records || [], selected.columns);
    if (selected.errors?.length) {
        const issues = named('details');
        issues.append(named('summary', `隔离 ${selected.errors.length} 条记录`));
        const records = named('div');
        renderTable(records, selected.errors);
        issues.append(records);
        byId('stage-records').append(issues);
    }
}

const STATUS_LABELS = {
    BIAS_VERIFIED: '偏差已核验',
    BIAS_UNVERIFIED: '偏差待核',
    LATE_CALIBRATION_SEALED: '迟到校准已封存',
    METER_IDENTITY_MISMATCH: '表号不符',
};
const CHANNEL_LABELS = {pressure: '排气压力', vibration: '轴承振动'};
const CHANNEL_UNITS = {pressure: 'kPa', vibration: 'mm/s'};

function badge(status) {
    const tone = status === 'BIAS_VERIFIED' ? 'verified'
        : status === 'LATE_CALIBRATION_SEALED' ? 'sealed' : 'review';
    return named('span', STATUS_LABELS[status] ?? status, `badge ${tone}`);
}

function makeTable(headers, records, fill) {
    const table = named('table');
    const head = table.createTHead().insertRow();
    headers.forEach(([, label]) => {
        const cell = named('th', label);
        cell.scope = 'col';
        head.append(cell);
    });
    const body = table.createTBody();
    records.forEach((record) => fill(body.insertRow(), record));
    return table;
}

function renderProvenance(snapshot) {
    const target = byId('provenance');
    const recon = snapshot.reconciliation || {};
    const evidence = recon.meter_swap || [];
    const samples = recon.meter_swap_samples || [];
    const ledger = recon.meter_swap_ledger || [];
    target.replaceChildren();
    if (!evidence.length) {
        byId('provenance-summary').textContent = '';
        target.append(named('p', '本班没有换表核验记录', 'empty'));
        return;
    }
    const verified = evidence.filter((row) => row.status === 'BIAS_VERIFIED').length;
    const review = evidence.filter((row) => row.status === 'BIAS_UNVERIFIED').length;
    byId('provenance-summary').textContent =
        `${verified} 个通道偏差已核验 · ${review} 个通道待核 · ${samples.length} 个交叠点`;
    const body = named('div', undefined, 'provenance-body');

    body.append(named('h3', '换表核验'));
    body.append(makeTable(
        [['unit', '机组'], ['channel', '通道'], ['status', '结论'], ['offset', '偏差'],
         ['overlap_points', '交叠点'], ['effective_minute', '生效分钟']],
        evidence,
        (line, row) => {
            line.insertCell().textContent = row.unit;
            line.insertCell().textContent = CHANNEL_LABELS[row.channel] ?? row.channel;
            line.insertCell().append(badge(row.status));
            line.insertCell().textContent = row.offset === null
                ? '—' : `${text(row.offset)} ${CHANNEL_UNITS[row.channel] ?? ''}`;
            line.insertCell().textContent = text(row.overlap_points);
            line.insertCell().textContent = text(row.effective_minute);
        },
    ));

    body.append(named('h3', '点检样例（同一工况交叠读数）'));
    if (samples.length) {
        body.append(makeTable(
            [['unit', '机组'], ['channel', '通道'], ['minute', '分钟'], ['condition', '工况'],
             ['old', '旧表'], ['new', '新表'], ['delta', '偏差'], ['adopted_offset', '采用偏差']],
            samples,
            (line, row) => {
                line.insertCell().textContent = row.unit;
                line.insertCell().textContent = CHANNEL_LABELS[row.channel] ?? row.channel;
                line.insertCell().textContent = text(row.minute);
                line.insertCell().textContent = row.condition ?? '—';
                line.insertCell().textContent = text(row.old);
                line.insertCell().textContent = text(row.new);
                line.insertCell().textContent = text(row.delta);
                line.insertCell().textContent = row.adopted_offset === null ? '—' : text(row.adopted_offset);
            },
        ));
    } else {
        body.append(named('p', '没有满足同一工况的交叠点', 'empty'));
    }

    if (ledger.length) {
        body.append(named('h3', '交班后补录的校准（封存，不改写本班告警）'));
        body.append(makeTable(
            [['unit', '机组'], ['channel', '通道'], ['recorded', '记录分钟'], ['reason', '处理'],
             ['would_have_status', '若当时已知']],
            ledger,
            (line, row) => {
                line.insertCell().textContent = row.unit;
                line.insertCell().textContent = CHANNEL_LABELS[row.channel] ?? row.channel;
                line.insertCell().textContent = text(row.recorded);
                const reason = line.insertCell();
                if (row.kind === 'SEALED') reason.append(badge(row.reason));
                else reason.textContent = STATUS_LABELS[row.reason] ?? row.reason;
                line.insertCell().textContent = row.would_have_status
                    ? (STATUS_LABELS[row.would_have_status] ?? row.would_have_status) : '—';
            },
        ));
    }
    target.append(body);
}

function render(snapshot) {
    active = snapshot;
    selectedRow = null;
    if (typeof selection !== 'number') selection = snapshot.stages.length - 1;
    byId('run-id').textContent = snapshot.run_id;
    byId('export').disabled = false;
    renderMetrics(snapshot.metrics);
    renderRows();
    renderEvidence();
    renderProvenance(snapshot);
    const chart = byId('chart');
    chart.replaceChildren();
    drawProjectChart(chart, snapshot.series.filter(({value}) => Number.isFinite(value)).slice(0, 14), snapshot.stages);
}

async function getResult(url, options) {
    const response = await fetch(url, options);
    if (!response.ok) {
        const error = await response.json().catch(() => null);
        throw new Error(error?.message || `读取失败（${response.status}）`);
    }
    return response.json();
}

function announce(message, error = false) {
    byId('status').textContent = message;
    byId('status').classList.toggle('error', error);
}

stageLinks.forEach((link, index) => {
    link.addEventListener('click', () => {
        if (!active) return;
        selection = index;
        renderEvidence();
        byId('evidence').scrollIntoView({block:'nearest'});
        byId('evidence-heading').focus({preventScroll:true});
    });
});
byId('row-filter').addEventListener('input', () => { if (active) renderRows(); });
byId('scenario').addEventListener('submit', async (event) => {
    event.preventDefault();
    const button = byId('submit');
    const capacity = byId('capacity').valueAsNumber;
    button.disabled = true;
    announce('正在计算');
    try {
        render(await getResult('/api/scenario', {
            method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({capacity})
        }));
        announce('方案已更新');
    } catch (error) {
        announce(error.message, true);
    } finally {
        button.disabled = false;
    }
});
byId('export').addEventListener('click', () => {
    if (!active) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(active, null, 2)], {type:'application/json'}));
    const link = named('a');
    link.href = url;
    link.download = `${document.body.dataset.project}-${active.run_id}.json`;
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
});
byId('print')?.addEventListener('click', () => window.print());

(async () => {
    try {
        render(await getResult('/api/overview'));
        announce('样例已就绪');
        byId('submit').disabled = false;
    } catch (error) {
        announce(error.message, true);
    }
})();
