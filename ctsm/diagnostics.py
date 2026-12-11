"""Diagnósticos locais baseados em mensagens observadas do servidor."""
import re

RULES = (
    ("Java", r"UnsupportedClassVersionError|Unsupported Java version|only recognizes class file versions",
     "A JVM recusou uma classe compilada para outra versão.",
     "O servidor ou um mod pode exigir uma versão diferente do Java.",
     "Confira a versão exigida pelo Minecraft e pelos mods e ajuste o executável no perfil."),
    ("Dependência", r"\bmod\b.*\brequires\b.*\bof\b|depends on .*which is missing|missing mandatory dependencies",
     "O carregador relatou uma dependência obrigatória ausente ou incompatível.",
     "A dependência pode estar desativada, ausente ou instalada em outra versão.",
     "Confira o identificador e a versão citados e compare com o inventário de mods."),
    ("Mods", r"Incompatible mods found|ModResolutionException|incompatible with (?:Minecraft|mod)",
     "O carregador sinalizou incompatibilidade entre mods ou versões.",
     "O JAR pode ter sido publicado para outra versão do jogo ou do carregador.",
     "Confira a versão do JAR e as restrições declaradas antes de alterar a instalação."),
    ("Porta", r"FAILED TO BIND TO PORT|(?:BindException: )?Address already in use",
     "O servidor relatou que o endereço está em uso.",
     "Outro processo pode estar escutando na porta configurada.",
     "Identifique o processo que usa a porta e confira server-port."),
    ("Memória", r"OutOfMemoryError|Could not reserve enough space|There is insufficient memory",
     "O Java relatou falha de alocação.",
     "O limite da JVM ou a memória disponível pode ser insuficiente.",
     "Compare o RSS, o limite da JVM e a memória disponível. Investigue a carga e os mods."),
    ("Fabric", r"FabricLoader.*(?:Exception|failed)|Failed to load Fabric|Failed to load mod",
     "Foi registrada uma falha de carregamento.",
     "Um JAR ou a versão do Fabric Loader pode estar incompatível.",
     "Leia as linhas próximas no console para identificar o mod ou a causa original."),
    ("Inicialização", r"Failed to start the minecraft server|Could not create the Java Virtual Machine|Unable to access jarfile",
     "Uma etapa da inicialização falhou.",
     "A configuração, as opções JVM ou o JAR podem impedir a inicialização.",
     "Confira o console completo e valide os caminhos e opções de inicialização."),
    ("Encerramento", r"Java encerrou inesperadamente \(código -?\d+\)",
     "O supervisor detectou que o processo Java encerrou inesperadamente.",
     "Pode ter ocorrido uma falha da JVM ou um encerramento externo.",
     "Correlacione o código de saída com as últimas linhas do console."),
    ("Playit", r"Falha ao iniciar o Playit|agente Playit encerrou|Playit não abriu o socket|Erro de conexão|Credencial inválida",
     "O Playit ou o supervisor relatou uma falha do agente.",
     "A credencial, o socket local ou a conexão do agente pode estar indisponível.",
     "Confira o estado e o log em Integrações → Playit."),
)
RULES = tuple((category, re.compile(pattern, re.I), description, cause, fix)
              for category, pattern, description, cause, fix in RULES)
LOG_PREFIX = re.compile(r"^\[(?:\d\d:\d\d:\d\d)\] \[(?:Server thread|main|Worker-Main[^/]*)/[^\]]+\]:\s*")


class Diagnostics:
    def __init__(self):
        self.stream = None
        self.sequence = 0
        self.problems = {}

    def update(self, snapshot):
        if snapshot.get("stream") != self.stream:
            self.stream = snapshot.get("stream")
            self.sequence = 0
            self.problems.clear()
        for sequence, line in snapshot.get("lines", [])[-300:]:
            if sequence <= self.sequence:
                continue
            self.sequence = sequence
            self.observe(line)
        for line in reversed(snapshot.get("events", [])[:20]):
            self.observe(line, event=True)
        if line := snapshot.get("playit_error"):
            self.observe(line, event=True)
        return list(reversed(self.problems.values()))[:9]

    def observe(self, line, event=False):
        evidence = line.strip()[:600]
        message = LOG_PREFIX.sub("", evidence)
        if not event and (message.startswith(("<", "[Not Secure]", "[Server]")) or (message == evidence and message.startswith("["))):
            return
        for category, pattern, description, cause, fix in RULES:
            if (category in {"Playit", "Encerramento"}) != event:
                continue
            if pattern.search(message):
                self.problems[category] = {"category": category, "severity": "aviso" if category == "Playit" else "erro",
                                           "description": description, "evidence": evidence, "cause": cause, "fix": fix}
                break
