"""Páginas administrativas carregadas sob demanda."""
import json
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLineEdit,
    QMessageBox, QPlainTextEdit, QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)

from . import admin, integrations, mods, storage, supervisor
from .core import child, db, properties, read_json
from .widgets import button, fill, label, page, size, surface, table

UNKNOWN = "Indisponível"
TRANSLATIONS = {"true": "Sim", "false": "Não", "peaceful": "Pacífico", "easy": "Fácil",
                "normal": "Normal", "hard": "Difícil", "survival": "Sobrevivência",
                "creative": "Criativo", "adventure": "Aventura", "spectator": "Espectador",
                "required": "Obrigatório", "optional": "Opcional", "unsupported": "Sem suporte",
                "release": "Estável", "beta": "Beta", "alpha": "Alfa"}


def row(layout, *widgets):
    toolbar = QHBoxLayout()
    for widget in widgets:
        toolbar.addWidget(widget)
    toolbar.addStretch()
    layout.addLayout(toolbar)


def selected(view, column=0):
    item = view.item(view.currentRow(), column)
    return item.text() if item else ""


class Pages:
    def __init__(self, window):
        self.window = window
        self.root = window.root

    def confirm(self, message):
        return QMessageBox.question(self.window, "Confirmar operação", message,
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def run(self, fn, refresh=None):
        def success(value):
            self.window.statusBar().showMessage("Operação concluída.", 4000)
            if refresh:
                refresh()
        self.window.work(fn, success)

    def players(self):
        widget, layout = page("Jogadores")
        tabs = QTabWidget()
        layout.addWidget(tabs)
        online = table(["Jogador", "Operador", "Lista de permissões", "Ping", "Dimensão", "Avatar"])
        history = table(["Jogador", "Entrada", "Saída", "Tempo de jogo"])
        tabs.addTab(online, "Conectados")
        tabs.addTab(history, "Sessões")
        state = label("", "muted", True)
        layout.addWidget(state)
        name = QLineEdit()
        name.setPlaceholderText("Nome do jogador")
        for view in (online, history):
            view.itemSelectionChanged.connect(lambda view=view: name.setText(selected(view)))
        actions = QComboBox()
        for action, description in (
            ("kick", "Expulsar"), ("ban", "Banir"), ("pardon", "Remover banimento"),
            ("op", "Conceder OP"), ("deop", "Remover OP"), ("whitelist add", "Adicionar à lista"),
            ("whitelist remove", "Remover da lista"), ("tp", "Teletransportar"),
            ("gamemode", "Modo de jogo"), ("tell", "Mensagem privada")):
            actions.addItem(description, action)
        argument = QLineEdit()
        argument.setPlaceholderText("Destino, modo ou mensagem")
        def execute():
            try:
                action = actions.currentData()
                command = admin.player_command(action, name.text().strip(), argument.text().strip())
            except ValueError as exc:
                state.setText(str(exc))
                return
            if action in {"ban", "op", "deop", "whitelist remove"} and not self.confirm(f"Executar a ação para {name.text()}?"):
                return
            self.window.rpc("command", command=command)

        def refresh():
            snapshot = self.window.snapshot
            def collect():
                ops = {entry["name"].casefold() for entry in read_json(self.root / "ops.json", [])}
                whitelist = {entry["name"].casefold() for entry in read_json(self.root / "whitelist.json", [])}
                with db(self.root) as conn:
                    records = conn.execute("SELECT player,entered,exited FROM sessions ORDER BY id DESC LIMIT 500").fetchall()
                return ops, whitelist, records

            def display(data):
                ops, whitelist, records = data
                players = snapshot.get("players")
                metrics = snapshot.get("player_metrics", {})
                def player_row(player):
                    data = metrics.get(player, {})
                    return (player, "Sim" if player.casefold() in ops else "Não",
                            "Sim" if player.casefold() in whitelist else "Não",
                            data["ping"] + " ms" if "ping" in data else UNKNOWN,
                            data.get("dimension", UNKNOWN), UNKNOWN)
                fill(online, [player_row(player) for player in players or []])
                stamp = lambda value: time.strftime("%d/%m/%Y %H:%M:%S", time.localtime(value))
                fill(history, [(player, stamp(entered), stamp(exited) if exited else "Em andamento",
                                f"{int((exited or time.time()) - entered)} s") for player, entered, exited in records])
                state.setText("Lista on-line indisponível." if players is None else
                              f"{len(players)} conectado(s) · Histórico registrado pelo supervisor.")
            self.window.work(collect, display)

        row(layout, name, actions, argument, button("Executar", execute, True))
        row(layout, button("Consultar ping e dimensão",
                           lambda: self.window.rpc("inspect_player", name=name.text().strip())),
            button("Atualizar", refresh))
        refresh()
        timer = QTimer(widget)
        timer.timeout.connect(lambda: refresh() if widget.isVisible() else None)
        timer.start(5000)
        return widget

    def mods(self):
        widget, layout = page("Mods")
        tabs = QTabWidget()
        layout.addWidget(tabs)
        installed = QWidget()
        il = QVBoxLayout(installed)
        remote = QWidget()
        rl = QVBoxLayout(remote)
        tabs.addTab(installed, "Instalados")
        tabs.addTab(remote, "Modrinth")
        view = table(["Arquivo", "Nome", "Versão", "Estado", "Ambiente Fabric", "Tamanho", "Diagnóstico"])
        il.addWidget(view, 1)
        detail = label("", "muted", True)
        il.addWidget(detail)
        rows = []

        def refresh():
            def display(data):
                rows[:] = data
                fill(view, [(m["file"], m.get("name", "—"), m.get("version", "—"),
                             "Ativo" if m["enabled"] else "Desativado",
                             {"*": "Cliente e servidor", "server": "Servidor", "client": "Cliente"}.get(m.get("environment"), UNKNOWN),
                             size(m["size"]), " · ".join(filter(None, [
                                 "Duplicado" if m["duplicate"] else "",
                                 "Ausentes: " + ", ".join(m["missing"]) if m["missing"] else "",
                                 "Incompatíveis: " + ", ".join(m["incompatible"]) if m["incompatible"] else "",
                                 "Conflitos: " + ", ".join(m["conflicts"]) if m["conflicts"] else "",
                                 m.get("error", "")])) or "—") for m in rows])
            self.window.work(lambda: mods.inventory(self.root), display)

        def describe():
            index = view.currentRow()
            if 0 <= index < len(rows):
                mod = rows[index]
                detail.setText(str(mod.get("description", ""))[:600] + "\nDependências: " +
                               ", ".join(f"{k} ({v})" for k, v in mod.get("depends", {}).items()))
        view.itemSelectionChanged.connect(describe)

        def mutate(action):
            filename = selected(view)
            if filename and self.confirm(f"{'Remover' if action == 'remove' else 'Alternar o estado de'} {filename}? Será feita uma cópia do arquivo."):
                self.run(lambda: mods.mutate(self.root, filename, action), refresh)

        version = QLineEdit("26.3")
        version.setPlaceholderText("Versão do Minecraft")
        version.setMaximumWidth(100)
        term = QLineEdit()
        term.setPlaceholderText("Pesquisar no Modrinth")
        remote_view = table(["Projeto", "Nome", "Descrição", "Cliente", "Servidor"])
        info = label("Resultados para Fabric com suporte a servidor.", "muted", True)

        def search():
            query, target = term.text().strip(), version.text().strip()
            def display(results):
                fill(remote_view, [(m["project_id"], m["title"], m["description"][:95],
                                    TRANSLATIONS.get(m["client_side"], UNKNOWN),
                                    TRANSLATIONS.get(m["server_side"], UNKNOWN))
                                   for m in results])
                info.setText(f"{len(results)} resultado(s) para Fabric / Minecraft {target}.")
            self.window.work(lambda: mods.search(query, target), display)
        term.returnPressed.connect(search)

        def choose(items, target, replaces=None):
            if not items:
                info.setText("Nenhuma versão disponível para os filtros.")
                self.window.statusBar().showMessage("Nenhuma atualização compatível identificada.", 6000)
                return
            choices = [f"{item['version_number']} · {TRANSLATIONS.get(item['version_type'], UNKNOWN)} · {item['id']}" for item in items[:60]]
            choice, ok = QInputDialog.getItem(self.window, "Versão do mod", "Selecione a versão",
                                              choices, 0, False)
            if not ok:
                return
            item = items[choices.index(choice)]
            deps = sum(d["dependency_type"] == "required" for d in item.get("dependencies", []))
            profile_version = self.window.snapshot.get("version")
            if profile_version != target:
                QMessageBox.warning(self.window, "Versão do servidor",
                                    f"Servidor detectado: {profile_version or UNKNOWN}. Instalação suspensa.")
                return
            if self.confirm(f"Instalar {item['version_number']} no servidor? Dependências obrigatórias declaradas no Modrinth: {deps}."):
                self.run(lambda: mods.install(self.root, item, target, replaces), refresh)

        def update():
            filename = selected(view)
            target = self.window.snapshot.get("version")
            if filename and target:
                self.window.work(lambda: mods.update_for(self.root, filename, target),
                                 lambda candidate: choose([candidate] if candidate else [], target, filename))

        def install():
            project, target = selected(remote_view), version.text().strip()
            if project:
                self.window.work(lambda: mods.compatible(project, target), lambda items: choose(items, target))

        row(il, button("Atualizar lista", refresh), button("Ativar / desativar", lambda: mutate("toggle")),
            button("Remover", lambda: mutate("remove")), button("Verificar atualização", update))
        row(rl, term, version, button("Pesquisar", search, True), button("Instalar versão", install))
        rl.addWidget(remote_view, 1)
        rl.addWidget(info)
        refresh()
        return widget

    def worlds(self):
        widget, layout = page("Mundos")
        view = table(["Mundo", "Ativo", "Tamanho", "Dimensões"])
        layout.addWidget(view, 2)
        packs = table(["Datapack"])
        layout.addWidget(label("Datapacks do mundo selecionado", "section"))
        layout.addWidget(packs, 1)

        def refresh():
            def collect():
                entries = []
                for name in storage.worlds(self.root):
                    folder = storage.world(self.root, name)
                    dims = [d.relative_to(folder / "dimensions").as_posix()
                            for d in folder.glob("dimensions/*/*") if d.is_dir()]
                    dims.extend(d for d in ("DIM-1", "DIM1") if (folder / d).is_dir())
                    entries.append((name, "Sim" if name == storage.active(self.root) else "Não",
                                    size(storage.bytes_used(folder)), ", ".join(dims) or "—"))
                return entries
            self.window.work(collect, lambda data: fill(view, data))

        def refresh_packs():
            name = selected(view)
            if name:
                folder = storage.world(self.root, name) / "datapacks"
                self.window.work(lambda: [(p.name,) for p in sorted(folder.iterdir())] if folder.is_dir() else [],
                                 lambda data: fill(packs, data) if selected(view) == name else None)
        view.itemSelectionChanged.connect(refresh_packs)

        def create():
            name, ok = QInputDialog.getText(self.window, "Criar mundo", "Nome do novo mundo")
            if ok and name and self.confirm("Usar este nome como mundo ativo? O Minecraft gerará o mundo na próxima inicialização."):
                self.run(lambda: storage.select(self.root, name, create=True), refresh)

        def import_world(directory=False):
            if directory:
                source = QFileDialog.getExistingDirectory(self.window, "Selecionar pasta de mundo")
            else:
                source, _ = QFileDialog.getOpenFileName(self.window, "Selecionar mundo ZIP", "", "ZIP (*.zip)")
            if source:
                name, ok = QInputDialog.getText(self.window, "Importar mundo", "Nome da pasta de destino",
                                                text=Path(source).stem)
                if ok and name:
                    self.run(lambda: storage.restore(self.root, name, Path(source)), refresh)

        def activate():
            name = selected(view)
            if name and self.confirm(f"Selecionar {name} como mundo ativo na próxima inicialização?"):
                self.run(lambda: storage.select(self.root, name), refresh)

        def reset():
            name = selected(view)
            if not name:
                return
            choice, ok = QInputDialog.getItem(self.window, "Redefinir dimensão", "Dimensão",
                                               ["Nether", "End"], 0, False)
            if ok and self.confirm(f"Redefinir {choice} de {name}? A dimensão atual será copiada antes de sua remoção."):
                dimension = "DIM-1" if choice == "Nether" else "DIM1"
                self.run(lambda: storage.reset_dimension(self.root, name, dimension), refresh)

        def pack(remove=False):
            name = selected(view)
            if not name:
                return
            source = selected(packs) if remove else QFileDialog.getOpenFileName(
                self.window, "Adicionar datapack", "", "Datapack ZIP (*.zip)")[0]
            if source and (not remove or self.confirm(f"Remover {source} após criar uma cópia?")):
                self.run(lambda: storage.datapack(self.root, name, Path(source), remove), refresh_packs)

        def backup():
            name = selected(view)
            if name:
                self.window.work(lambda: supervisor.request(self.root, "backup", world=name),
                                 lambda _: self.window.statusBar().showMessage("Backup solicitado. Consulte a página Backups.", 6000))

        row(layout, button("Criar", create, True), button("Importar ZIP", import_world),
            button("Importar pasta", lambda: import_world(True)), button("Tornar ativo", activate),
            button("Atualizar", refresh))
        row(layout, button("Backup deste mundo", backup), button("Redefinir dimensão", reset),
            button("Adicionar datapack", pack), button("Remover datapack", lambda: pack(True)))
        refresh()
        return widget

    def backups(self):
        widget, layout = page("Backups")
        note = label("Os backups incluem o mundo selecionado. Com Java gerenciado em execução, o backup manual "
                     "desliga o servidor com stop e o inicia novamente após a cópia.", "muted", True)
        layout.addWidget(note)
        view = table(["Arquivo", "Tamanho", "Criado em"])
        layout.addWidget(view, 1)
        estimate = label("Calculando tamanho do mundo…", "muted", True)
        layout.addWidget(estimate)

        def refresh():
            def collect():
                folder = storage.archive_folder(self.root)
                items = [(p.name, size(p.stat().st_size), time.strftime("%d/%m/%Y %H:%M:%S",
                          time.localtime(p.stat().st_mtime))) for p in sorted(folder.glob("*.zip"), reverse=True)]
                world = storage.world(self.root, storage.active(self.root))
                return items, storage.bytes_used(world)
            def display(data):
                fill(view, data[0])
                estimate.setText(f"Estimativa do mundo ativo antes da compressão: {size(data[1])}.")
            self.window.work(collect, display)

        def create():
            running = self.window.snapshot.get("managed")
            if running and not self.confirm("Salvar e desligar o servidor temporariamente para copiar o mundo?"):
                return
            self.run(lambda: supervisor.request(self.root, "backup", allow_stop=bool(running)), refresh)

        def source():
            name = selected(view)
            return child(storage.archive_folder(self.root), name) if name else None

        def verify():
            archive = source()
            if archive:
                self.run(lambda: storage.verify(archive))

        def restore():
            archive = source()
            if not archive:
                return
            name, ok = QInputDialog.getText(self.window, "Restaurar backup", "Nome da pasta de destino")
            if ok and name and self.confirm(f"Restaurar {archive.name} em {name}? O mundo existente será copiado antes da substituição."):
                self.run(lambda: storage.restore(self.root, name, archive, replace=True), refresh)

        backup_status = label("", "muted", True)
        layout.addWidget(backup_status)

        def update_status():
            if not widget.isVisible():
                return
            snapshot = self.window.snapshot
            busy = bool(snapshot.get("backup"))
            event = next((item for item in snapshot.get("events", []) if "backup" in item.lower()), "")
            if event != backup_status.property("event"):
                backup_status.setProperty("event", event)
                if event:
                    refresh()
            backup_status.setText("Backup em andamento…" if busy else event)
        timer = QTimer(widget)
        timer.timeout.connect(update_status)
        timer.start(1500)
        row(layout, button("Criar backup", create, True), button("Verificar integridade", verify),
            button("Restaurar", restore), button("Atualizar", refresh))
        refresh()
        return widget

    def integrations(self):
        widget, layout = page("Integrações")
        tabs = QTabWidget()
        layout.addWidget(tabs)
        panels = {}
        for heading in ("Playit", "Chunky", "VoxyServer", "Simple Voice Chat"):
            panel = QWidget()
            body = QVBoxLayout(panel)
            tabs.addTab(panel, heading)
            panels[heading] = body
        playit = panels["Playit"]
        play_state = label("", "muted", True)
        playit.addWidget(play_state)
        play_logs = QPlainTextEdit()
        play_logs.setReadOnly(True)
        play_logs.setPlaceholderText("Aguardando logs do Playit.")
        playit.addWidget(play_logs, 1)

        chunky = panels["Chunky"]
        dimension, x, z, radius = (QLineEdit(v) for v in ("minecraft:overworld", "0", "0", "512"))
        shape = QComboBox()
        shape.addItem("Quadrado", "square")
        shape.addItem("Círculo", "circle")
        form = QFormLayout()
        for heading, item in (("Dimensão", dimension), ("Centro X", x), ("Centro Z", z), ("Raio em blocos", radius), ("Formato", shape)):
            form.addRow(heading, item)
        chunky.addLayout(form)
        chunky_state = label("", "muted", True)
        chunky.addWidget(chunky_state)
        def configure(start=False):
            try:
                commands = integrations.chunky_commands(dimension.text().strip(), int(x.text()), int(z.text()),
                                                        int(radius.text()), shape.currentData())
            except ValueError as exc:
                chunky_state.setText(str(exc))
                return
            if start:
                world, shape_arg, center, radius_arg = [command.split(" ", 2)[2] for command in commands]
                commands = [f"chunky start {world} {shape_arg} {center} {radius_arg}"]
            self.run(lambda: supervisor.request(self.root, "chunky", commands=commands), refresh)

        def action(command):
            self.run(lambda: supervisor.request(self.root, "chunky", commands=["chunky " + command]), refresh)
        row(chunky, button("Aplicar seleção", configure), button("Iniciar", lambda: configure(True), True),
            button("Pausar", lambda: action("pause")), button("Continuar", lambda: action("continue")))
        row(chunky, button("Cancelar tarefa", lambda: action("cancel") if self.confirm("Solicitar cancelamento da tarefa Chunky?") else None),
            button("Confirmar no Chunky", lambda: action("confirm") if self.confirm("Confirmar a operação pendente no Chunky?") else None))
        chunky.addStretch()

        voxy = panels["VoxyServer"]
        lod = label("", "muted", True)
        voxy.addWidget(lod)
        voxy_editor = QPlainTextEdit()
        voxy.addWidget(voxy_editor, 1)
        voice = panels["Simple Voice Chat"]
        voice_data = label("", "muted", True)
        voice.addWidget(voice_data)
        voice.addStretch()

        def refresh():
            shot = self.window.snapshot
            update_playit(shot)
            def display(data):
                chunky_state.setText((shot.get("chunky") or "Aguardando progresso no console.")
                                      if data["chunky"] else "Chunky não encontrado.")
                lod.setText(("\n".join(f"{name} · {size(amount)}" for name, amount in data["caches"])
                             or "Armazenamento de LODs indisponível.") if data["voxy_installed"] else "VoxyServer não encontrado.")
                if not voxy_editor.document().isModified():
                    voxy_editor.setPlainText(json.dumps(data["voxy"], indent=2, ensure_ascii=False))
                voice_data.setText(("Socket UDP local: " + {True: "vinculado", False: "não detectado",
                                    None: UNKNOWN}[data["udp"]] + "\n" +
                                    "\n".join(f"{key}: {value}" for key, value in data["voice"].items()))
                                   if data["voice_installed"] else "Simple Voice Chat não encontrado.")
            self.window.work(lambda: integrations.details(self.root, shot.get("pid")), display)

        def addresses_for(shot):
            reported = shot.get("playit_addresses", [])
            configured = self.window.settings["address"]
            return list(dict.fromkeys(([configured] if configured else []) + reported))

        def update_playit(shot):
            status = shot.get("agent", UNKNOWN)
            error = shot.get("playit_error")
            lines = [f"Conexão Playit · {status}"]
            if error and error != status:
                lines.append(error)
            lines.extend(addresses_for(shot) or ["Nenhum endereço identificado."])
            play_state.setText("\n".join(lines))
            logs = "\n".join(shot.get("playit_logs", []))
            if logs != play_logs.toPlainText():
                play_logs.setPlainText(logs)

        def copy():
            items = addresses_for(self.window.snapshot)
            if items:
                QApplication.clipboard().setText("\n".join(items))

        def save_voxy():
            raw = voxy_editor.toPlainText()
            self.run(lambda: integrations.save_voxy(self.root, raw), refresh)

        row(playit, button("Iniciar agente", lambda: self.window.rpc("start_agent"), True),
            button("Desligar agente", lambda: self.window.rpc("stop_agent")), button("Copiar endereços", copy))
        row(voxy, button("Salvar configurações", save_voxy),
            button("Limpar cache de LODs", lambda: self.run(lambda: integrations.clear_voxy(self.root), refresh)
                   if self.confirm("Copiar e limpar o cache LOD do mundo ativo?") else None))
        def live():
            if not widget.isVisible():
                return
            shot = self.window.snapshot
            current = (shot.get("agent"), shot.get("playit_error"), addresses_for(shot),
                       shot.get("playit_logs"), shot.get("chunky"))
            if current == getattr(widget, "last_integration_status", None):
                return
            widget.last_integration_status = current
            update_playit(shot)
            if shot.get("chunky"):
                chunky_state.setText(shot["chunky"])
        timer = QTimer(widget)
        timer.timeout.connect(live)
        timer.start(1500)
        row(voxy, button("Consultar estatísticas no console",
                         lambda: self.window.rpc("command", command="voxyserver stats")))
        row(layout, button("Atualizar integrações", refresh))
        refresh()
        return widget

    def settings(self):
        widget, layout = page("Configurações")
        scroller = QScrollArea()
        scroller.setWidgetResizable(True)
        layout.addWidget(scroller, 1)
        content = QWidget()
        scroller.setWidget(content)
        body = QVBoxLayout(content)
        panel, preview = surface()
        preview.addWidget(label("Prévia multiplayer", "section"))
        head = QHBoxLayout()
        icon_view = label()
        icon_view.setFixedSize(68, 68)
        head.addWidget(icon_view)
        info = label("", "muted", True)
        head.addWidget(info, 1)
        preview.addLayout(head)
        body.addWidget(panel)
        form = QFormLayout()
        body.addLayout(form)
        original = {}
        fields = {}
        panel_fields = {}
        pending_icon = None

        for key, (heading, default) in admin.FIELDS.items():
            if default in {"true", "false"} or key in {"difficulty", "gamemode"}:
                field = QComboBox()
                values = admin.MODES if key == "gamemode" else admin.DIFFICULTIES if key == "difficulty" else ("true", "false")
                for value in values:
                    field.addItem(TRANSLATIONS[value], value)
            else:
                field = QLineEdit(default)
            fields[key] = field
            form.addRow(heading, field)

        def current(field):
            return field.currentData() if isinstance(field, QComboBox) else field.text()

        def set_value(field, value):
            if isinstance(field, QComboBox):
                index = field.findData(str(value))
                if index < 0:
                    field.addItem(str(value), str(value))
                    index = field.count() - 1
                field.setCurrentIndex(index)
            else:
                field.setText(str(value))

        def update():
            motd = re.sub(r"§.", "", current(fields["motd"])).replace("\\n", "\n")
            snapshot = self.window.snapshot
            players = snapshot.get("players")
            count = str(len(players)) if players is not None else "?"
            info.setText(f"{motd}\n{count}/{current(fields['max-players'])} · {snapshot.get('version') or UNKNOWN}")

        for key in ("motd", "max-players"):
            fields[key].textChanged.connect(update)
        body.addWidget(label("Perfil local", "section"))
        options = QFormLayout()
        body.addLayout(options)
        for key, heading in admin.PANEL.items():
            if key in {"restart", "playit_auto"}:
                field = QComboBox()
                for value in ("false", "true"):
                    field.addItem(TRANSLATIONS[value], value)
            else:
                field = QLineEdit()
            panel_fields[key] = field
            options.addRow(heading, field)

        def read():
            def display(items):
                props, config = items
                for key, (_, default) in admin.FIELDS.items():
                    value = props.get(key, default)
                    set_value(fields[key], value.replace("\n", "\\n") if key == "motd" else value)
                    original[key] = current(fields[key]) if key != "motd" else value
                for key in admin.PANEL:
                    args = config["jvm"]
                    if key in {"minimum", "maximum"}:
                        prefix = "-Xms" if key == "minimum" else "-Xmx"
                        value = next((arg[4:] for arg in args if arg.startswith(prefix)), "2G" if key == "minimum" else "4G")
                    elif key == "jvm":
                        value = shlex.join([arg for arg in args if not arg.startswith(("-Xms", "-Xmx"))])
                    else:
                        value = config[key]
                        if isinstance(value, bool):
                            value = str(value).lower()
                    set_value(panel_fields[key], value)
                pixmap = QPixmap(str(self.root / "server-icon.png"))
                if not pixmap.isNull():
                    icon_view.setPixmap(pixmap.scaled(64, 64))
                update()
            self.window.work(lambda: (properties(self.root / "server.properties"), self.window.settings), display)

        def icon():
            nonlocal pending_icon
            filename, _ = QFileDialog.getOpenFileName(self.window, "Selecionar ícone 64 × 64", "", "PNG (*.png)")
            if filename:
                image = QImage(filename)
                if image.width() != 64 or image.height() != 64:
                    self.window.statusBar().showMessage("Selecione um PNG de 64 × 64 pixels.", 7000)
                    return
                data = QByteArray()
                buffer = QBuffer(data)
                buffer.open(QIODevice.OpenModeFlag.WriteOnly)
                image.save(buffer, "PNG")
                pending_icon = bytes(data)
                icon_view.setPixmap(QPixmap.fromImage(image))

        def save():
            nonlocal pending_icon
            values = {key: current(field) for key, field in fields.items()}
            values["motd"] = values["motd"].replace("\\n", "\n")
            edited = {k: v for k, v in values.items() if original.get(k) != v}
            config = {key: current(field) for key, field in panel_fields.items()}
            icon_bytes = pending_icon
            if (edited or icon_bytes) and not self.confirm("Gravar alterações nos arquivos do servidor? Entram em vigor após a próxima inicialização."):
                return
            def completed(_):
                nonlocal pending_icon
                original.update(values)
                if pending_icon == icon_bytes:
                    pending_icon = None
                self.window.statusBar().showMessage("Configurações salvas. JVM e propriedades valem na próxima inicialização.", 8000)
            self.window.work(lambda: admin.save_settings(self.root, values, config, bool(edited), icon_bytes, edited), completed)

        def switch():
            target = QFileDialog.getExistingDirectory(self.window, "Selecionar pasta do servidor", str(self.root))
            if target and Path(target).resolve() != self.root:
                subprocess.Popen([sys.executable, "-m", "ctsm.ui", target], start_new_session=True)

        body.addWidget(label("Alterações no servidor, ícone e JVM entram em vigor após reiniciar.", "muted", True))
        row(body, button("Salvar", save, True), button("Alterar ícone", icon), button("Abrir outro servidor", switch))
        read()
        return widget
