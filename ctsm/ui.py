"""Janela de operação, telemetria e console."""
import collections
import logging
import os
import sys
import time
from itertools import takewhile
from pathlib import Path

from PySide6.QtCore import QLocale, QSize, QThreadPool, QTimer, Qt, Slot
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QCompleter, QFileDialog, QFrame,
    QGridLayout, QHBoxLayout, QLineEdit, QMainWindow, QScrollArea, QStackedWidget,
    QTextEdit, QVBoxLayout, QWidget,
)

from . import mods, status, supervisor
from .core import DEFAULT, atomic, settings, tail
from .monitor import Monitor
from .widgets import ACCENT, MUTED, PANEL, Work, apply_theme, button, formatted, icon, label, page, rule, size, surface

STATES = {"offline": "Desligado", "online": "On-line", "iniciando": "Iniciando",
          "desligando": "Desligando", "erro": "Falha", "externo": "Processo externo"}
COLORS = {"online": "#91d5b1", "offline": MUTED, "iniciando": "#eac187",
          "desligando": "#eac187", "erro": "#f2a5ad", "externo": ACCENT}
DASHBOARD_SECONDS = 300
UNKNOWN = "Indisponível"
COMMANDS = "help list stop save-all say tell kick ban pardon op deop whitelist tp gamemode chunky spark tick".split()


class Window(QMainWindow):
    def __init__(self, root):
        super().__init__()
        self.root = root
        self.setWindowTitle("CT Server Manager")
        self.resize(1130, 750)
        self.setMinimumSize(760, 520)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(5)
        self.monitor = Monitor()
        self.samples = collections.deque(maxlen=3601)
        self.logs = collections.deque(maxlen=3000)
        self.commands = collections.deque(maxlen=100)
        self.settings = settings(root)
        self.snapshot = {}
        self.inventory = []
        self.pages = {}
        self.jobs = {}
        self.sequence = 0
        self.polling = False
        self.next_metric = 0
        self.last_inventory = 0
        self.next_probe = 0
        self.external_status = {}
        self.selected = ""
        self.interval = 300
        self.console = None
        self.graph = None
        self.status = label("Conectando…", "muted", True)
        self.status_icon = label()
        self.status_icon.setFixedSize(18, 18)
        self.status_icon.setPixmap(icon("dot", MUTED).pixmap(18, 18))
        self.status_icon.setToolTip(self.status.text())

        wrapper = QWidget()
        content = QHBoxLayout(wrapper)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(0)
        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(204)
        self.sidebar = side
        nav = QVBoxLayout(side)
        nav.setContentsMargins(12, 19, 12, 14)
        nav.setSpacing(4)
        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(6, 0, 0, 0)
        brand_mark = label()
        brand_mark.setPixmap(icon("brand", ACCENT, 24).pixmap(24, 24))
        brand_mark.setToolTip("CT Server Manager")
        brand_row.addWidget(brand_mark)
        self.brand = label("CT Server Manager", "brand")
        brand_row.addWidget(self.brand, 1)
        nav.addLayout(brand_row)
        nav.addSpacing(21)
        self.stack = QStackedWidget()
        from .pages import Pages
        other = Pages(self)
        routes = [
            ("Visão geral", "overview", self.dashboard),
            ("Console", "terminal", self.console_page),
            ("Hardware", "hardware", self.hardware),
            ("Jogadores", "players", other.players),
            ("Mods", "mods", other.mods),
            ("Mundos", "worlds", other.worlds),
            ("Backups", "backups", other.backups),
            ("Integrações", "links", other.integrations),
            ("Configurações", "settings", other.settings),
        ]
        self.routes = {name: factory for name, _, factory in routes}
        self.nav = {}
        for name, glyph, _ in routes:
            control = button(name, lambda name=name: self.navigate(name))
            control.setCheckable(True)
            control.setAccessibleName(name)
            control.setToolTip(name)
            control.setObjectName("nav")
            control.setIconSize(QSize(18, 18))
            control.setIcon(icon(glyph))
            self.nav[name] = control
            control.toggled.connect(
                lambda checked, control=control, glyph=glyph:
                control.setIcon(icon(glyph, ACCENT if checked else MUTED)))
            nav.addWidget(control)
        nav.addStretch()
        nav.addWidget(rule())
        footer = QHBoxLayout()
        footer.setContentsMargins(6, 7, 0, 0)
        footer.addWidget(self.status_icon)
        footer.addWidget(self.status, 1)
        nav.addLayout(footer)
        content.addWidget(side)
        content.addWidget(self.stack, 1)
        self.setCentralWidget(wrapper)
        self.navigate("Visão geral")
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(1000)
        self.poll()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "nav"):
            return
        compact = event.size().width() < 960
        if compact != getattr(self, "compact", None):
            self.compact = compact
            self.sidebar.setFixedWidth(62 if compact else 204)
            self.brand.setVisible(not compact)
            self.status.setVisible(not compact)
            for title, control in self.nav.items():
                control.setText("" if compact else title)
                control.setProperty("compact", compact)
                control.style().unpolish(control)
                control.style().polish(control)
        self.arrange_dashboard(event.size().width())

    def arrange_dashboard(self, width):
        columns = 6 if width >= 1120 else 3
        if columns == getattr(self, "card_columns", None):
            return
        self.card_columns = columns
        for i, card in enumerate(self.metric_cards):
            self.metric_grid.removeWidget(card)
            self.metric_grid.addWidget(card, i // columns, i % columns)
        for i in range(6):
            self.metric_grid.setColumnStretch(i, int(i < columns))

    def show_state(self, text, color):
        if self.status.text() == text:
            return
        self.status_icon.setPixmap(icon("dot", color).pixmap(18, 18))
        self.status_icon.setToolTip(text)
        self.status.setText(text)
        self.server_state.setText(text)
        self.server_state.setStyleSheet(f"color:{color}")

    def navigate(self, name):
        if name not in self.pages:
            widget = self.routes[name]()
            self.pages[name] = widget
            self.stack.addWidget(widget)
        for route, control in self.nav.items():
            control.setChecked(route == name)
        self.selected = name
        self.stack.setCurrentWidget(self.pages[name])
        self.render()

    def work(self, fn, ok=None, error=None):
        task = Work(fn)
        self.jobs[task.result] = task

        def complete(value, exc):
            if exc:
                logging.warning("evento=falha_operacao tipo=%s mensagem=%s", type(exc).__name__, str(exc))
                if error:
                    error(exc)
                else:
                    self.statusBar().showMessage(str(exc), 12000)
            elif ok:
                ok(value)

        task.result.callback = complete
        task.result.finished.connect(self.work_completed, Qt.ConnectionType.QueuedConnection)
        self.pool.start(task)

    @Slot(object, object)
    def work_completed(self, value, error):
        signal = self.sender()
        task = self.jobs.pop(signal, None)
        if task is not None:
            signal.callback(value, error)

    def rpc(self, action, **data):
        if action == "restart":
            from PySide6.QtWidgets import QMessageBox
            if QMessageBox.question(self, "Confirmar reinicialização",
                                    "Reiniciar agora? Jogadores conectados serão desconectados.") != QMessageBox.StandardButton.Yes:
                return
            data["confirmed"] = True
        self.work(lambda: supervisor.request(self.root, action, **data),
                  lambda _: self.statusBar().showMessage("Solicitação enviada.", 3500))

    def poll(self):
        if self.polling:
            return
        self.polling = True
        root = self.root
        sequence = self.sequence
        stream = getattr(self, "stream", None)

        def read():
            try:
                snapshot = supervisor.request(root, "snapshot", since=sequence, stream=stream)
            except OSError:
                supervisor.ensure(root)
                snapshot = supervisor.request(root, "snapshot")
            now = time.monotonic()
            sample = config = inventory = None
            if snapshot["state"] == "externo":
                if now >= self.next_probe:
                    self.next_probe = now + 5
                    try:
                        self.external_status = status.probe(root)
                    except (OSError, EOFError, ValueError):
                        self.external_status = {}
                snapshot["external_status"] = self.external_status
            else:
                self.next_probe = 0
                self.external_status = {}
            if now >= self.next_metric:
                config = settings(root)
                sample = self.monitor.sample(root, snapshot["pid"])
                self.next_metric = now + config["interval"]
            if now >= self.last_inventory:
                inventory = mods.inventory(root)
                self.last_inventory = now + 30
            return snapshot, sample, config, inventory

        def receive(data):
            self.polling = False
            self.snapshot, sample, config, inventory = data
            self.settings = config or self.settings
            if inventory is not None:
                self.inventory = inventory
                self.inventory_ready = True
            if sample:
                sample["tps"] = self.snapshot["tps"]
                self.samples.append(sample)
            lines = self.snapshot["lines"]
            if self.snapshot.get("stream") != getattr(self, "stream", None):
                self.stream = self.snapshot.get("stream")
                self.sequence = 0
                self.logs.clear()
                if self.console:
                    self.rebuild_console()
            if lines:
                self.sequence = lines[-1][0]
                self.logs.extend(line for _, line in lines)
                if self.console and self.selected == "Console":
                    self.append_console([line for _, line in lines])
                elif self.console:
                    self.console_dirty = True
            state = self.snapshot["state"]
            if state == "erro" and getattr(self, "last_state", "") != "erro":
                QApplication.alert(self, 7000)
                self.statusBar().showMessage("O processo Java falhou. Consulte o console.", 12000)
            self.last_state = state
            self.show_state(STATES[state], COLORS[state])
            self.render()

        def failed(exc):
            self.polling = False
            self.show_state("Sem conexão", COLORS["erro"])
            self.statusBar().showMessage(str(exc), 5000)

        self.work(read, receive, failed)

    def render(self):
        if self.selected == "Visão geral":
            self.render_dashboard()
        elif self.selected == "Hardware":
            self.render_hardware()
        elif self.selected == "Console" and self.console_dirty:
            self.rebuild_console()

    def dashboard(self):
        widget, layout = page("Visão geral")
        scroller = QScrollArea()
        scroller.setWidgetResizable(True)
        layout.addWidget(scroller)
        body = QWidget()
        scroller.setWidget(body)
        col = QVBoxLayout(body)
        col.setContentsMargins(0, 0, 1, 0)
        col.setSpacing(14)
        panel, box = surface()
        self.server_name = label(self.root.name, "section", True)
        title_row = QHBoxLayout()
        title_row.addWidget(self.server_name, 1)
        self.server_state = label("Conectando…", "serverState")
        title_row.addWidget(self.server_state)
        box.addLayout(title_row)
        self.server_detail = label("Aguardando o supervisor…", "muted", True)
        box.addWidget(self.server_detail)
        controls = QHBoxLayout()
        self.start = button("Iniciar", lambda: self.rpc("start"), True)
        self.stop = button("Desligar", lambda: self.rpc("stop"))
        self.restart = button("Reiniciar", lambda: self.rpc("restart"))
        for control in (self.start, self.stop, self.restart):
            control.setEnabled(False)
            controls.addWidget(control)
        controls.addStretch()
        box.addLayout(controls)
        col.addWidget(panel)
        self.metric_grid = QGridLayout()
        self.metric_grid.setSpacing(8)
        self.metric_cards = []
        self.cards = {}
        self.inventory_ready = False
        for key in ("Jogadores", "Em atividade", "TPS / MSPT", "CPU do sistema", "Memória", "Mods ativos"):
            card, detail = surface()
            detail.addWidget(label(key, "muted", True))
            self.cards[key] = label("—", "metric", True)
            self.cards[key].setToolTip(UNKNOWN)
            detail.addWidget(self.cards[key])
            self.metric_cards.append(card)
        col.addLayout(self.metric_grid)
        self.arrange_dashboard(self.width())

        telemetry, telemetry_layout = surface()
        heading = QHBoxLayout()
        heading.addWidget(label("Telemetria", "section"), 1)
        heading.addWidget(label("Últimos 5 minutos", "muted"))
        telemetry_layout.addLayout(heading)
        plots = QHBoxLayout()
        plots.setSpacing(12)
        self.dashboard_plots = {}
        for key, name, color, limit in (
            ("cpu", "CPU do sistema (%)", ACCENT, 100),
            ("ram", "RAM do sistema (%)", "#83c9bf", 100),
            ("tps", "Servidor (TPS)", "#c3acdf", 20),
        ):
            column = QVBoxLayout()
            column.addWidget(label(name, "muted"))
            graph, curve = self.plot(color)
            graph.setAccessibleName(name + " nos últimos cinco minutos")
            graph.setFixedHeight(148)
            graph.setMouseEnabled(x=False, y=False)
            graph.setMenuEnabled(False)
            graph.hideButtons()
            graph.setXRange(-DASHBOARD_SECONDS, 0, padding=0)
            graph.setYRange(0, limit, padding=.10)
            graph.getAxis("bottom").setTicks([[(-270, "−4,5 min"), (-150, "−2,5 min"), (-30, "−30 s")]])
            graph.getAxis("bottom").setStyle(textFillLimits=[(0, .95)])
            graph.getAxis("left").setTicks([[(0, "0"), (limit / 2, str(limit // 2)), (limit, str(limit))]])
            column.addWidget(graph)
            availability = label("Aguardando amostras", "muted")
            column.addWidget(availability)
            plots.addLayout(column, 1)
            self.dashboard_plots[key] = curve, availability
        telemetry_layout.addLayout(plots)
        col.addWidget(telemetry)
        activity = QHBoxLayout()
        for attr, heading in (("dash_players", "Jogadores conectados"), ("dash_events", "Últimos acontecimentos")):
            frame, detail = surface()
            detail.addWidget(label(heading, "section"))
            value = label(UNKNOWN, "muted", True)
            setattr(self, attr, value)
            detail.addWidget(value)
            activity.addWidget(frame, 1)
        col.addLayout(activity)
        col.addStretch()
        return widget

    def render_dashboard(self):
        data = self.snapshot
        if not data:
            return
        players = data["players"]
        external = data.get("external_status", {})
        player_count = len(players) if players is not None else external.get("count")
        uptime = data["uptime"]
        sample = self.samples[-1] if self.samples else {}
        tps = data["tps"]
        mspt = data["mspt"]
        state = data["state"]
        addresses = data.get("playit_addresses", [])
        address = self.settings["address"] or (addresses[0] if addresses else UNKNOWN)
        version = data.get("version") or UNKNOWN
        loader = data.get("loader") or UNKNOWN
        playit = data["agent"]
        error = data.get("playit_error")
        detail = f"Playit: {playit}  ·  Endereço público: {address}"
        if error and error != playit:
            detail += f"\n{error}"
        self.server_detail.setText(f"Minecraft {version}  ·  {loader}\n{detail}")
        values = (str(player_count) if player_count is not None else UNKNOWN,
                  f"{uptime // 3600}h {uptime % 3600 // 60:02}min" if uptime is not None else UNKNOWN,
                  ((f"{tps:g}" if tps is not None else "—") + " / " +
                   (f"{mspt:g} ms" if mspt is not None else "—"))
                  if tps is not None or mspt is not None else UNKNOWN,
                  f"{sample['cpu']:.1f}%" if sample else UNKNOWN,
                  size(sample.get("used")), str(sum(m["enabled"] for m in self.inventory)) if self.inventory_ready else UNKNOWN)
        for control, value in zip(self.cards.values(), values):
            control.setText("—" if value == UNKNOWN else value)
            control.setToolTip(value)
        self.render_telemetry()
        if players is not None:
            player_text = ", ".join(players) or "Nenhum jogador conectado"
        elif external.get("sample"):
            player_text = "Amostra do servidor: " + ", ".join(external["sample"])
        elif player_count == 0:
            player_text = "Nenhum jogador conectado"
        else:
            player_text = UNKNOWN
        self.dash_players.setText(player_text)
        self.dash_events.setText("\n".join(data["events"][:8]) or "Nenhum evento registrado nesta sessão.")
        self.start.setEnabled(state in {"offline", "erro"} and not data.get("backup"))
        self.stop.setEnabled(data["managed"] and state != "desligando" and not data.get("backup"))
        self.restart.setEnabled(data["managed"] and state != "desligando" and not data.get("backup"))

    def render_telemetry(self):
        if not self.samples:
            return
        now = self.samples[-1]["time"]
        recent = list(takewhile(lambda item: now - item["time"] <= DASHBOARD_SECONDS,
                                reversed(self.samples)))
        samples = recent[::-1]
        offsets = [item["time"] - now for item in samples]
        for key, (curve, availability) in self.dashboard_plots.items():
            values = [item.get(key) for item in samples]
            if any(value is not None for value in values):
                curve.setData(offsets, [value if value is not None else float("nan") for value in values])
            else:
                curve.clear()
            latest = self.snapshot.get("tps") if key == "tps" else values[-1]
            unit = " TPS" if key == "tps" else "%"
            availability.setText(f"{latest:g}{unit}" if latest is not None else UNKNOWN)

    @staticmethod
    def plot(color):
        import pyqtgraph as pg
        graph = pg.PlotWidget(background=PANEL)
        graph.showGrid(x=False, y=True, alpha=.16)
        for name in ("bottom", "left"):
            axis = graph.getAxis(name)
            axis.setPen("#45505c")
            axis.setTextPen(MUTED)
        curve = graph.plot(pen=pg.mkPen(color, width=2), antialias=True, connect="finite",
                           symbol="o", symbolSize=3, symbolPen=None, symbolBrush=color)
        return graph, curve

    def console_page(self):
        widget, layout = page("Console")
        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Pesquisar no console")
        self.search.textChanged.connect(lambda: self.rebuild_console())
        self.level = QComboBox()
        self.level.addItems(["Todos os níveis", "INFO", "WARN", "ERROR"])
        self.level.currentIndexChanged.connect(lambda: self.rebuild_console())
        self.scroll = QCheckBox("Rolagem automática")
        self.scroll.setChecked(True)
        filters.addWidget(self.search, 1)
        filters.addWidget(self.level)
        filters.addWidget(self.scroll)
        filters.addWidget(button("Exportar", self.export_logs))
        layout.addLayout(filters)
        self.console = QTextEdit()
        self.console.setObjectName("console")
        self.console.setPlaceholderText("Os logs do servidor aparecem aqui.")
        self.console.setReadOnly(True)
        self.console.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        self.console.document().setMaximumBlockCount(3000)
        layout.addWidget(self.console, 1)
        row = QHBoxLayout()
        self.entry = QLineEdit()
        self.entry.setPlaceholderText("Digite um comando")
        self.entry.setObjectName("command")
        self.entry.returnPressed.connect(self.send)
        completer = QCompleter(COMMANDS, self.entry)
        self.entry.setCompleter(completer)
        row.addWidget(self.entry, 1)
        row.addWidget(button("Enviar", self.send, True))
        self.history = QComboBox()
        self.history.setMinimumContentsLength(16)
        self.history.addItem("Histórico de comandos")
        self.history.activated.connect(lambda i: self.entry.setText(self.history.itemText(i)) if i else None)
        row.addWidget(self.history)
        layout.addLayout(row)
        self.rebuild_console()
        return widget

    def send(self):
        command = self.entry.text().strip().removeprefix("/")
        if command:
            self.rpc("command", command=command)
            self.commands.appendleft(command)
            self.history.clear()
            self.history.addItems(["Histórico de comandos", *self.commands])
            self.entry.clear()

    def export_logs(self):
        target, _ = QFileDialog.getSaveFileName(self, "Exportar console", "console.txt", "Texto (*.txt)")
        if target:
            data = "\n".join(self.logs).encode()
            self.work(lambda: atomic(Path(target), data))

    def append_console(self, lines):
        if not self.console:
            return
        pattern = self.search.text().casefold()
        level = self.level.currentText()
        matches = [formatted(line) for line in lines if pattern in line.casefold()
                   and (self.level.currentIndex() == 0 or f"/{level}]" in line
                        or level == "ERROR" and "Exception" in line)]
        if not matches:
            return
        bar = self.console.verticalScrollBar()
        position = bar.value()
        cursor = QTextCursor(self.console.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.beginEditBlock()
        for line in matches:
            if not self.console.document().isEmpty():
                cursor.insertBlock()
            cursor.insertHtml(line)
        cursor.endEditBlock()
        bar.setValue(bar.maximum() if self.scroll.isChecked() else position)

    def rebuild_console(self):
        self.console_dirty = False
        if self.console:
            self.console.clear()
            self.append_console(self.logs)

    def hardware(self):
        widget, layout = page("Hardware")
        row = QHBoxLayout()
        row.addWidget(label("Janela do gráfico", "muted"))
        intervals = QComboBox()
        for seconds, text in ((60, "1 minuto"), (300, "5 minutos"), (900, "15 minutos"), (3600, "1 hora")):
            intervals.addItem(text, seconds)
        intervals.setCurrentIndex(1)
        def change_interval():
            self.interval = intervals.currentData()
            self.render_hardware()
        intervals.currentIndexChanged.connect(change_interval)
        row.addWidget(intervals)
        source = QComboBox()
        for key, name in (("cpu", "CPU total"), ("ram", "RAM total"), ("gpu", "GPU"),
                          ("read", "Leitura em MiB/s"), ("write", "Escrita em MiB/s"),
                          ("rx", "Recepção em MiB/s"), ("tx", "Envio em MiB/s")):
            source.addItem(name, key)
        source.currentIndexChanged.connect(self.render_hardware)
        self.graph_source = source
        row.addWidget(source)
        row.addStretch()
        layout.addLayout(row)
        panel, plot_layout = surface()
        self.graph, self.curve = self.plot(ACCENT)
        self.curve.setSymbol(None)
        self.graph.setLabel("bottom", "Segundos")
        self.graph.showGrid(x=True, y=True, alpha=.16)
        plot_layout.addWidget(self.graph)
        layout.addWidget(panel, 2)
        scroller = QScrollArea()
        scroller.setWidgetResizable(True)
        self.hardware_details = label(UNKNOWN, "muted", True)
        self.hardware_details.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroller.setWidget(self.hardware_details)
        layout.addWidget(scroller, 1)
        return widget

    def render_hardware(self):
        if not self.graph or not self.samples:
            return
        data = self.samples[-1]
        now = data["time"]
        metric = self.graph_source.currentData()
        factor = 1024 ** 2 if metric in {"read", "write", "rx", "tx"} else 1
        points = [(item["time"] - now, item[metric] / factor) for item in self.samples
                  if now - item["time"] <= self.interval and item.get(metric) is not None]
        self.curve.setData([x for x, _ in points], [y for _, y in points])
        self.graph.setXRange(-self.interval, 0, padding=0)
        self.graph.setLabel("left", "MiB/s" if factor > 1 else "%")
        def measurement(key, unit=""):
            value = data.get(key)
            return f"{value:g}{unit}" if value is not None else UNKNOWN
        def usage(key):
            value = data.get(key)
            if not value:
                return UNKNOWN
            cpu = f"{value['cpu']}%" if value["cpu"] is not None else UNKNOWN
            return f"{cpu} CPU · {size(value['ram'])} RSS"
        temp = "  ·  ".join(f"{key}: {value:g} °C" for key, value in data["temperatures"].items())
        cores = "  ·  ".join(f"{i + 1}: {value:g}%" for i, value in enumerate(data["cores"]))
        self.hardware_details.setText(
            f"Sistema inteiro: {data['cpu']}% CPU · {size(data['used'])} em uso · {size(data['available'])} disponível\n"
            f"Minecraft servidor: {usage('server')}\nMinecraft cliente: {usage('client')}\n"
            f"Núcleos: {cores}\nFrequência: {measurement('mhz', ' MHz')}  ·  {temp or UNKNOWN}\n"
            f"Swap: {size(data['swap'])} / {size(data['swap_total'])}  ·  Espaço livre: {size(data['disk'])}\n"
            f"Disco: ↓ {size(data['read'])}/s ↑ {size(data['write'])}/s  ·  Rede: ↓ {size(data['rx'])}/s ↑ {size(data['tx'])}/s\n"
            f"GPU: {measurement('gpu', '%')}  ·  VRAM: {measurement('vram', ' MiB')} / "
            f"{measurement('vram_total', ' MiB')}  ·  Temperatura da GPU: {measurement('gpu_temp', ' °C')}")


def main():
    if os.geteuid() == 0:
        raise SystemExit("Execute como usuário comum.")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    app = QApplication([sys.argv[0]])
    app.setApplicationName("CT Server Manager")
    apply_theme(app)
    QLocale.setDefault(QLocale("pt_BR"))
    root = Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else DEFAULT
    if not root.is_dir():
        chosen = QFileDialog.getExistingDirectory(None, "Selecione a pasta do servidor", str(Path.home()))
        if not chosen:
            return 0
        root = Path(chosen)
    window = Window(root.resolve())
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
