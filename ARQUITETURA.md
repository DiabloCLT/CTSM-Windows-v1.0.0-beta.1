# Arquitetura

## Processos e comunicação

`ctsm.ui`, `ctsm.pages` e `ctsm.widgets` implementam a interface Qt. A janela constrói páginas sob demanda. Um pool Qt recebe trabalho de I/O e sinaliza o resultado para a thread gráfica. O monitor, inventário e cliente de IPC são chamados fora da thread gráfica. A página Hardware carrega PyQtGraph ao abrir.

`ctsm.supervisor` é um processo Python iniciado em uma sessão independente. Um executor em sessão independente inicia Java e registra seu PID, horário de criação e resultado de saída no diretório privado do perfil. O Java mantém sua entrada em uma FIFO e grava a saída em `java.log`, renovado a cada inicialização. Assim o supervisor pode recuperar o console e reconstituir o estado ao voltar. O comando `stop` deixa o Minecraft salvar o mundo e encerrar pela sequência normal. O IPC usa um socket Unix no namespace abstrato Linux, JSON por linha e verificação de UID por `SO_PEERCRED`. A aplicação não abre portas TCP para controle. A consulta opcional ao servidor externo é somente ao protocolo de status Minecraft em loopback, sem autenticação administrativa.

O supervisor serializa mudanças de estado com um lock interno e impede a duplicação de processos gerenciados pelo mesmo perfil. O lock de Java é herdado pelo processo filho e vale enquanto ele estiver em execução. As operações offline compartilham o lock e verificam processos externos. Iniciações simultâneas por programas que ignoram o lock do aplicativo continuam sujeitas à coordenação externa. A espera por desligamento no backup tem limite e não envia sinal de encerramento forçado ao Java.

## Módulos

| Módulo | Responsabilidade |
| --- | --- |
| `core` | Perfil, SQLite, gravação atômica, validação de caminhos, locks, detecção de processos |
| `supervisor` | Java, console, eventos, reinício, Playit e agendamento |
| `monitor` e `status` | Métricas de sistema e status Minecraft local |
| `admin` | Validação das configurações e ações administrativas |
| `operations` | Preferências, ocorrências persistentes e histórico administrativo |
| `profiles` | Cadastro, validação de portas e formato portátil de perfis |
| `mods` | Metadados, diagnósticos, Modrinth e movimentação de arquivos |
| `storage` | Importação, seleção, datapacks, backup, retenção, restauração e dimensões |
| `integrations` | Chunky, VoxyServer, Playit e Simple Voice Chat |
| `widgets`, `ui` e `pages` | Componentes Qt, navegação, painel e formulários |

O histórico de jogadores fica em SQLite. A fila de console tem limite de 3.000 linhas, com lotes de até 300 por consulta. O aplicativo retém até 20 eventos por supervisor em memória e usa rotação para o log de eventos. O histórico de comandos da interface tem limite de 100 entradas. O executor externo é criado com argumentos explícitos. Nenhuma invocação usa shell.

## Perfis, agenda e histórico

Cada diretório canônico de servidor mantém identidade, estado e locks próprios. O cadastro privado de perfis associa nomes a diretórios canônicos. O host Tauri confirma os caminhos em diálogos nativos. A troca substitui apenas os três workers da ponte e revoga autorizações de importação da seleção anterior. Os processos Java, supervisor e Playit ficam sob o controle de seus respectivos perfis.

A agenda roda no loop existente do supervisor. Cada ocorrência é confirmada em arquivo privado com gravação atômica e lock antes do despacho. Backups reutilizam o pipeline existente e a limpeza compartilha seu lock de operação. A reinicialização programada exige aviso na mesma sessão Java e duas respostas recentes de `list` indicando zero jogadores. A recuperação preserva o próximo horário e registra o resultado desconhecido da ocorrência interrompida.

O histórico administrativo usa uma tabela SQLite limitada e armazena códigos de eventos, origem e detalhes estruturados. A autorização e o registro inicial das ações administrativas ocorrem antes do envio ao console. As notificações de desktop usam mensagens fixas. Evidências e argumentos sensíveis ficam fora do texto entregue ao sistema de notificações.

## Design da interface

O operador trabalha com Minecraft e o painel lado a lado. A navegação oferece acesso direto às áreas, com o estado principal no rodapé e ações do Java no topo da visão geral. Grafite e roxo distinguem superfícies, foco e seleção. Verde, âmbar e rosa indicam estados operacionais. Os painéis usam bordas discretas, tabelas densas e rolagem onde o conteúdo excede o espaço disponível.

## Interface Tauri

`desktop` contém o frontend React e o host Rust. O WebView envia operações para um comando Tauri local. O host executa `ctsm.desktop_bridge` com argumentos explícitos e usa JSON por stdin/stdout. Um worker persistente mantém o estado necessário para amostrar CPU, disco e rede. Operações administrativas e consultas de metadados usam workers separados para que a telemetria continue respondendo.

O bridge chama os módulos Python existentes para arquivos e configurações e reutiliza `supervisor.request` para o socket Unix. O supervisor, a propriedade dos processos Java e os locks de operações offline continuam no backend Python. Fechar a janela encerra o worker de amostragem do painel e deixa a sessão independente do supervisor em execução.

A galeria lê primeiro o inventário local. A arte das páginas visíveis é resolvida em segundo plano por hash, com cache privado e conteúdo raster do JAR ou do CDN oficial do Modrinth. O WebView recebe a imagem já validada como dados e não faz requisições diretas ao catálogo.

## Protocolo da candidata

O host Rust inicializa a ponte com um interpretador isolado e verifica o par protocolo e versão antes das consultas. O bootstrap reserva um descritor para frames JSON e descarta a saída incidental. Diagnósticos de inicialização registram metadados de exceção em diretório privado. O host registra a etapa, a categoria de erro e o status do filho. Consultas podem ser refeitas uma vez após perda de transporte. Alterações ficam sem repetição automática diante de um resultado desconhecido.

O próximo horário e o marcador pendente de uma ocorrência agendada são escritos juntos. Na recuperação, o supervisor registra a ocorrência como interrompida com resultado desconhecido. O backup usa o mesmo marcador até o fim do worker.
