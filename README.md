> Esta é a cópia de código para Windows portátil. O [guia Windows](WINDOWS.md) cobre execução, empacotamento e validação. O texto abaixo é a documentação de referência da edição Linux.

# CT Server Manager

Aplicação desktop em português brasileiro para operar servidores Minecraft Java locais no Gentoo. O perfil padrão aponta para `~/minecraft-server/server.jar`, com os argumentos informados para o OpenJDK 25.

## Instalação no Gentoo

Com Python 3, suporte ao módulo `venv` e acesso ao PyPI, execute como usuário comum:

```bash
cd ~/minecraft-server/ct-server-manager
./instalar-gentoo.sh
./iniciar.sh
```

O script cria `.venv` e registra o lançador no diretório de aplicações do usuário. Escolha outro Python com `CTSM_PYTHON=/caminho/para/python3 ./instalar-gentoo.sh` caso a combinação de arquitetura e versão instalada não tenha wheels. O ambiente virtual precisa das bibliotecas gráficas do Qt em tempo de execução. Em uma sessão Hyprland, `QT_QPA_PLATFORM=wayland ./iniciar.sh` seleciona Wayland explicitamente. Se a instalação Qt oferecer XWayland, `QT_QPA_PLATFORM=xcb ./iniciar.sh` pode ser usado para diagnóstico. Java, os arquivos Fabric e o agente Playit são instalados e configurados independentemente do painel.

Para abrir outro servidor, passe o diretório a `./iniciar.sh "/caminho/do servidor"` ou use **Abrir outro servidor** na página Configurações.

## Operação

- **Visão geral e console.** O painel inicia Java com `nogui`, lê a saída do processo e envia comandos pelo stdin do Java. Fechar e reabrir a interface mantém o supervisor e sua sessão. Para desligar, use **Desligar** ou `stop`. Um Java já iniciado fora do painel é detectado pelo JAR e diretório. O painel pode seguir `logs/latest.log` e consultar a contagem local quando o protocolo de status está habilitado. A lista nessa situação é a amostra retornada pelo servidor. A entrada de console de um processo externo continua no terminal original.
- **Hardware.** O histórico em memória mantém até 3.601 amostras. A página apresenta as janelas de 1, 5, 15 e 60 minutos, uso total e por núcleo, RAM, swap, temperaturas, rede, disco e dados NVIDIA quando disponíveis. O total do sistema inclui servidor e cliente. A RAM por processo é RSS. A detecção do cliente usa a classe Java de entrada e `--gameDir`. As taxas de disco e rede são agregadas no sistema.
- **Jogadores.** Sessões gerenciadas são registradas em SQLite. As ações administrativas enviam comandos por nome, incluindo jogadores em modo offline. O botão de consulta solicita ping pelo spark e dimensão por `data get entity` quando o servidor aceita os comandos. Avatar permanece indisponível. Os comandos de teleporte aceitam um jogador ou três coordenadas absolutas, e o modo de jogo usa os identificadores vanilla.
- **Mods.** O inventário lê JARs Fabric, dependências, IDs, aliases, metadados de JARs aninhados e arquivos desativados. O ambiente Fabric `*` indica que o mod pode carregar em ambos os lados. A obrigatoriedade no cliente e servidor aparece na pesquisa Modrinth quando declarada pelo projeto. O inventário verifica IDs e predicados de versão e sinaliza restrições declaradas em `breaks` e `conflicts`. Ela ainda não resolve todo o grafo de versões do Fabric nem baixa dependências automaticamente. As atualizações usam a identificação por SHA-512 e a versão compatível publicada no Modrinth. Os downloads são conferidos pelo hash antes de movimentar arquivos. Mods fora do Modrinth e arquivos sem correspondência por hash exigem gestão manual.
- **Configurações.** As propriedades alteradas são gravadas em arquivos temporários no mesmo diretório e substituídas atomicamente, com cópia do original. Comentários e chaves não editadas são preservados. JVM, propriedades e ícone valem na próxima inicialização. Para argumentos adicionais da JVM, o painel aceita uma lista explícita de opções de inicialização e GC. Os caminhos de Java e Playit devem apontar para executáveis locais com permissões seguras. A interface Tauri pede confirmação nativa quando esses caminhos são alterados. A prévia usa o MOTD em texto, o PNG de 64 × 64 e a contagem do painel. O formulário não edita RCON.
- **Mundos.** **Criar** seleciona um novo nome e deixa a geração a cargo do Minecraft na próxima inicialização. É possível importar uma pasta ou ZIP, copiar um mundo, alterar a seleção, gerenciar datapacks ZIP e redefinir Nether ou End. A redefinição reconhece o layout legado e o layout inspecionado em Minecraft 26.3. A restauração extrai para uma pasta temporária, valida o arquivo e faz uma cópia do destino antes de trocar as pastas.
- **Backups.** Os arquivos ZIP incluem o mundo inteiro, incluindo dimensões, dados de jogadores e datapacks, com verificação de CRC e estimativa de espaço. Para um backup manual com um servidor gerenciado on-line, o painel solicita confirmação, envia `stop`, aguarda a saída normal, copia o mundo e reinicia Java. Há interrupção para os jogadores. A agenda permanece ativa enquanto o supervisor estiver em execução. Com o servidor on-line, a tentativa requer um Java vanilla gerenciado, o mundo ativo em um subvolume Btrfs dedicado, sem montagens nem subvolumes aninhados, e o utilitário `btrfs` com permissões para criar e remover snapshots. O painel aguarda as confirmações de `save-off` e `save-all flush`, cria um snapshot somente leitura e restaura `save-on` antes de compactar. Se a operação ou a confirmação falhar, o painel informa o motivo e agenda outra tentativa sem desligar o servidor. Um registro persistente permite recuperar `save-on` para o mesmo processo Java após uma falha do supervisor. A retenção aplica-se aos arquivos automáticos. Backups manuais e snapshots já existentes em `alteracoes/` são preservados. Em **Configurações → Perfil local**, `0` (padrão) desativa a expiração de snapshots. Ao configurar de 1 a 365 dias, apenas snapshots novos gerados com a política ativa entram em `alteracoes/gerenciados/`. A limpeza ocorre após a próxima criação bem-sucedida de um snapshot gerenciado. A verificação e a restauração aceitam ZIP em modo armazenado ou Deflate, até 16 GiB por arquivo e 128 GiB descompactados por mundo. O backup de mundo não inclui os arquivos gerais de configuração, mods ou listas administrativas do servidor.
- **Playit.** O painel inicia `~/playit/playit` junto com o Minecraft por padrão. Desative essa opção em **Configurações → Perfil local**. O dashboard consulta a conexão pelo socket local em `~/.config/playit_gg/playit.sock`. Em **Integrações → Playit**, é possível iniciar ou desligar o agente independentemente, acompanhar os logs e copiar endereços. O Playit continua em execução quando a janela fecha. Para agentes externos, a saída ao vivo usa `~/playit/playit-cli`.
- **Chunky 1.5.66.** A seleção usa o identificador Fabric da dimensão, centro e raio em blocos, quadrado ou círculo. Use os controles de pausa, continuação e cancelamento. O painel exibe o progresso e o ETA quando publicados pelo mod no console. **Confirmar no Chunky** envia a confirmação pendente do próprio mod.
- **VoxyServer 1.2.5.** Exibe as configurações presentes e o tamanho do diretório de LODs. A edição preserva o conjunto de chaves e seus tipos. A limpeza exige confirmação, cópia e servidor desligado. O botão de estatísticas envia `voxyserver stats` e os resultados aparecem no console.
- **Simple Voice Chat 2.6.27.** Se o mod estiver instalado, exibe porta e propriedades de voz escolhidas e verifica se o processo Java tem um socket UDP local vinculado à porta. O socket local não comprova conectividade pelo túnel.

### Estado e recuperação

O estado é armazenado em `${XDG_STATE_HOME:-$HOME/.local/state}/ct-server-manager/<perfil>/`. Cada perfil usa o caminho canônico do servidor como identidade. Consulte `events-live.log` para eventos e `runner-errors-live.log` para erros de inicialização do Java. Os logs gerenciados de Java e Playit usam `java-live.log` e `playit-live.log`. Em **Configurações → Perfil local**, é possível ajustar o tamanho e a quantidade de segmentos dos logs gerenciados. Por padrão, cada fluxo mantém o segmento atual e até três anteriores de 8 MiB. Os arquivos de log da versão anterior são preservados. O supervisor aplica os limites de eventos no próximo início, e os executores de Java e Playit aplicam os próprios limites na próxima inicialização desses processos. O servidor continua a produzir os próprios logs. O Playit mantém a autenticação em seu mecanismo nativo. O painel não pede chaves nem senhas de RCON.

O supervisor é independente da janela. O Tauri mantém trabalhadores Python separados para telemetria, consultas e operações que podem alterar arquivos. Telemetria e consultas têm prazo para responder. Operações de disco longas continuam com a interface disponível e sem repetição automática após falha de conexão. Se ele cair, o painel se reconecta automaticamente e recupera o PID, o console e o estado do Java iniciado pelo supervisor atualizado. O botão **Desligar** envia o comando Minecraft `stop` para salvar o mundo antes de sair. Processos iniciados por versões anteriores continuam detectáveis como externos até a próxima inicialização pelo painel. Uma sessão do Hyprland, gerenciador de cgroups ou reinicialização do computador pode encerrar os processos independentemente do painel.

## Verificação

```bash
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m ctsm.benchmark --seconds 30
desktop-file-validate ct-server-manager.desktop
```

Nesta execução, o núcleo foi medido durante 30 segundos de repouso com consultas ao estado por segundo e telemetria a cada 3 segundos. O pico de RSS foi **27,71 MiB** e a CPU média foi **0,4% de um núcleo**. A medição usa um processo Python com supervisor e monitor no mesmo interpretador. Exclui Qt, Java, Playit, tráfego de IPC e o cliente Minecraft. As metas de RAM e CPU do aplicativo completo ainda não foram verificadas.

O ambiente inspecionado disponibilizou Python 3.14, OpenJDK 25 e psutil. O DNS do sandbox impediu instalar PySide6 e PyQtGraph. O sandbox também bloqueou a abertura de socket Unix e o acesso ao driver NVIDIA. Assim, a renderização, o teste ponta a ponta via IPC, os downloads reais do Modrinth e o Playit não foram validados nesta execução. Os testes de serviços usam dados temporários, incluindo um processo controlado para validar o ciclo de vida, sem iniciar o servidor real. A instalação encontrou duas versões do Fabric API. O painel foi desenvolvido para sinalizar essa duplicidade sem alterar automaticamente os arquivos.

## Referências

- [Especificação de metadados Fabric](https://wiki.fabricmc.net/documentation:fabric_mod_json_spec)
- [API oficial do Modrinth](https://docs.modrinth.com/api/)
- [Comandos oficiais do Chunky](https://github.com/pop4959/Chunky/wiki/Commands)
- [Comandos oficiais do spark](https://spark.lucko.me/docs/Command-Usage)
- [Suporte oficial do Playit](https://playit.gg/support/)
- [Arquitetura do CT Server Manager](ARQUITETURA.md)

## Interface Tauri em validação

O painel Tauri 2 usa React e TypeScript. O instalador mantém o ambiente Python e a entrada Qt. A interface Qt segue como padrão durante a validação.

No Gentoo, confira o slot do WebKitGTK antes de compilar. O Tauri 2 usa GTK 3, WebKitGTK 4.1, JavaScriptCoreGTK 4.1 e libsoup 3. A documentação oficial lista as dependências de sistema para [Gentoo](https://v2.tauri.app/start/prerequisites/#linux). Rust, Cargo, Node.js (20.19+ ou 22.12+) e npm também são necessários para a compilação.

```sh
pkg-config --modversion gtk+-3.0 webkit2gtk-4.1 javascriptcoregtk-4.1 libsoup-3.0
./instalar-gentoo.sh --tauri
./iniciar.sh --tauri /caminho/do/servidor
./iniciar.sh --qt /caminho/do/servidor
```

Para usar o Tauri pelo lançador após a validação, use `CTSM_INTERFACE=tauri` no ambiente do usuário. Em Hyprland, o backend gráfico é escolhido pelo GTK. O aplicativo usa uma janela opaca e funciona independentemente do sistema de init. O instalador não inicia o painel, o supervisor ou o Minecraft.

A galeria usa os metadados Fabric do JAR e procura arte no Modrinth somente quando o SHA-512 corresponde a um arquivo oficial da versão. Ícones locais têm prioridade. Imagens e metadados ficam em `mod-artwork` no diretório privado do perfil. Modrinth indisponível ou sem correspondência mantém a identificação local e os espaços reservados para arte.

Para desenvolvimento, a partir de `desktop`, use `npm run build` para verificar o frontend ou `npm run tauri -- dev` para abrir o desktop com o perfil padrão. Valide operações de administração em um perfil de teste antes de trocar a interface padrão.


### Telemetria e diagnóstico

A conexão com o supervisor usa a ponte persistente do Tauri. A janela visível consulta o estado normalmente a cada 2 segundos. O intervalo de amostragem pode ser alterado em **Configurações → Perfil local**. A janela oculta consulta o estado a cada 15 segundos e pausa a amostragem local. Os gráficos oferecem períodos de 5, 15 e 30 minutos e retêm no máximo 3.601 amostras em memória. A aba Hardware também mantém os períodos de 1 minuto e 1 hora. O gráfico marca uma lacuna ao mudar de processo Java ou retomar após uma desconexão.

A CPU do Java é a parcela da capacidade total do host, e sua RAM é o RSS. Hardware mostra os valores explícitos de `-Xms` e `-Xmx` e, quando compatível, o heap comprometido obtido com `jstat` do HotSpot. Essa leitura tem prazo e ocorre em cadência menor que CPU/RSS. Algumas JVMs, coletores, configurações e permissões deixam o heap indisponível. TPS e MSPT provêm das medições do Spark recebidas pelo supervisor. Vanilla também pode reportar dados básicos de jogadores pelo protocolo de status, quando habilitado.

O inventário inspeciona metadados Fabric com limites de índice ZIP, tamanho e descompactação. Dependências, restrições, duplicatas e compatibilidade indeterminada são apresentadas separadamente. A visão geral mantém diagnósticos recentes por categoria, com linha de evidência, possível causa e sugestão. O painel não aplica correções nem altera mods automaticamente.

#### Benchmark em perfil descartável

```sh
.venv/bin/python -m ctsm.benchmark --seconds 30 --mode idle
.venv/bin/python -m ctsm.benchmark --seconds 30 --mode monitor
node desktop/tests/benchmark-monitoring.mjs
```

O modo de monitoramento mede CPU e RSS da ponte Python, a latência com o handler de produção via stdio e a duração da coleta completa. O cenário usa um PID descartável em um perfil temporário. O benchmark Node mede somente a preparação das quatro séries de 30 minutos, sem incluir a renderização do navegador.


### Testes de longa duração

O executor exige uma duração explícita. Aceita `15m`, `1h`, `4h` e `8h`. Use a execução curta para conferir o ambiente ou testar a interrupção.

```sh
.venv/bin/python -m ctsm.soak --smoke-seconds 10 --output /tmp
.venv/bin/python -m ctsm.soak --duration 4h --output ./resultados
```

Com intervalo padrão de 2 segundos, uma execução de 8 horas agenda até 14.400 amostras. Cada execução cria seu próprio diretório de resultados com `samples.jsonl`, `events.jsonl`, `fixtures.log` e `summary.json`. `Ctrl+C` ou SIGTERM encerra os processos descartáveis e salva o resumo parcial. O executor alterna visibilidade, troca PIDs simulados e registra desconexões e estados simulados do Playit. O Node executa a lógica de histórico, gráficos e listeners. O resumo indica valores iniciais, finais e máximos de RSS, CPU, threads, descritores e processos filhos. A comparação entre medianas de três janelas de RSS sinaliza crescimento sustentado para investigação.

Em uma sessão gráfica com Wayland/X11 acessível, acrescente `--desktop-binary desktop/src-tauri/target/release/ct-server-manager` para abrir uma janela Tauri real com ponte descartável e medir o processo e os filhos WebKit. É possível navegar, minimizar e fechar essa janela durante a medição. As métricas do Node continuam separadas da medição nativa. Este modo usa IPC real entre WebView e Rust e uma ponte Python de teste. O supervisor de produção fica fora da sessão.

O benchmark `python -m ctsm.benchmark --mode mods` mede consultas repetidas de 120 JARs descartáveis pela ponte persistente. A análise usa um cache em memória por perfil e invalida suas leituras quando os arquivos ou a versão mudam. O cache de arte recusa novas gravações acima de 128 MiB e preserva os arquivos já armazenados. Logs e backups continuam sujeitos às políticas configuradas nas etapas anteriores.

O heap continua opcional. A ponte reconhece limites explícitos da JVM mesmo quando falta `jstat`, tenta a ferramenta compatível da instalação do Java quando disponível em um local do sistema e evita repetir diagnósticos com alta frequência. Para ZGC e coletores sem formato de capacidade validado, RSS e limites explícitos continuam disponíveis enquanto o heap comprometido fica indisponível.

## Etapa 5 no desktop Tauri

- **Operações → Agenda** cria tarefas recorrentes com horário inicial local, intervalo em horas e aviso prévio. O supervisor persiste o próximo horário, permite pausar, retomar e cancelar e avança a ocorrência antes de executar. Ao voltar de uma interrupção longa, consolida ocorrências vencidas. Reinicializações vencidas são puladas quando falta um aviso da mesma sessão ou uma lista recente de jogadores vazia. Cancelar uma agenda impede ocorrências futuras. Um backup já despachado continua até a conclusão segura.
- **Operações → Perfis** cadastra instalações com `server.jar`, renomeia o perfil selecionado e alterna a conexão na mesma janela. O Java não é iniciado pela troca. Configure portas diferentes em cada instalação para cadastrar ou duplicar. O painel reserva as portas declaradas de Minecraft, RCON e Query entre perfis cadastrados e verifica listeners visíveis antes de iniciar o Java.
- **Exportar, importar e duplicar** transferem JVM, intervalo de telemetria e limites de retenção. O formato `ctsm-profile` versão 1 aceita somente os campos listados na prévia. Para exportar, escolha um nome de arquivo que ainda não exista. Use uma pasta de servidor ainda sem perfil ou parâmetros locais para importar ou duplicar. As opções locais de executável, endereço, credenciais, agendas, mundos, mods e backups ficam fora do arquivo.
- **Jogadores → Acesso** consulta operadores, whitelist e banimentos por nome. O painel pede confirmação para mudanças de acesso e registra o comando administrativo solicitado e o resultado da entrega ao console. O Minecraft processa o comando depois dessa entrega. Atualize a lista para conferir o resultado.
- **Configurações** reúne as preferências de alerta, histórico, movimento, minimização e automação. O destino nativo usa `notify-send` quando disponível, com alertas no painel se a entrega falhar. Alto consumo significa pelo menos três amostras consecutivas com CPU ou RAM do sistema em 90% ou mais. Para usar avisos de backup da agenda avançada, desative primeiro o intervalo legado.
- **Operações → Histórico** apresenta até 200 atividades recentes, com nível, origem e horário. A retenção configurável guarda de 25 a 5.000 atividades. Mensagens administrativas e saídas de console ficam fora desse histórico.

### Ativação e limites

A agenda avançada, o registro de eventos e as ações auditadas de jogadores exigem a versão nova do supervisor. Uma instância que já estava em execução continua com o código anterior até sua próxima inicialização controlada. Planeje a atualização em uma janela de manutenção. A observação e as ações legadas disponíveis continuam conforme a versão em execução.

A sessão **Playit compartilhada** preserva o socket e a credencial já existentes. A primeira administração bem-sucedida vincula esse agente a um perfil. Para um agente independente, selecione **Isolada por perfil** e provisione manualmente o arquivo `playit.toml` no caminho exibido em Configurações, com acesso restrito ao usuário. Perfis importados e duplicados começam com o início automático do Playit desativado. A mudança de sessão requer reinicializar o supervisor depois de encerrar o agente anterior.

O backup agendado on-line mantém a exigência de Minecraft Java vanilla, mundo ativo e snapshot Btrfs. Quando essas condições faltam, o backup é adiado. A limpeza atua somente sobre diretórios privados de staging de ZIP criados pela aplicação e abandonados há mais de 24 horas. Snapshots Btrfs remanescentes exigem revisão manual.

A agenda usa intervalos de tempo absolutos. A hora apresentada acompanha o fuso do sistema. Uma queda entre gravar a ocorrência e enviar a tarefa pode pular uma execução. A confirmação de servidor vazio usa a resposta do console e a lista atual observada. O Minecraft ainda pode aceitar uma nova conexão no intervalo entre a checagem e o comando de parada.

## Distribuição v1.0.0-rc2

A candidata Linux usa o arquivo TAR.GZ separado da instalação atual. Consulte o guia de instalação e compatibilidade em [docs/INSTALACAO.md](docs/INSTALACAO.md), os procedimentos de backup e falhas de comunicação em [docs/OPERACAO-E-RECUPERACAO.md](docs/OPERACAO-E-RECUPERACAO.md) e o roteiro em [docs/CHECKLIST-LANCAMENTO.md](docs/CHECKLIST-LANCAMENTO.md).

Para desenvolvimento Tauri, configure `CTSM_REPO` com a raiz do projeto antes de executar o binário de desenvolvimento. Para distribuição, o executável encontra o backend ao lado dele ou usa o caminho absoluto calculado pelo lançador da pasta extraída.
