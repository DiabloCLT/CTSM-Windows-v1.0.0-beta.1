# CT Server Manager portátil para Windows 10 e 11 x64

## No computador que vai rodar o servidor

1. Extraia a pasta inteira `CTSM-Windows-Portable` do ZIP para o pendrive. Mantenha `CTSM.exe`, `backend`, `runtime` e `playit` juntos. Use um pendrive gravável com espaço para o servidor, o mundo e os backups.
2. Com uma **cópia** da instalação Fabric, coloque o launcher em `minecraft-server\server.jar` e copie `mods`, `config`, `world` ou a pasta indicada por `level-name`, `server.properties`, `eula.txt` e os demais arquivos do servidor. Preserve a compatibilidade entre versões do Minecraft, Fabric e mods. JARs, mundos e credenciais do seu servidor ficam fora do artefato do GitHub.
3. Abra `CTSM.exe` com a conta comum do Windows. O programa procura um `server.jar` na pasta `minecraft-server` ao lado do executável, na pasta do próprio executável ou em `minecraft-server` no diretório acima. A seleção anterior disponível tem prioridade. Use **Selecionar pasta do servidor** ou a seção de perfis para escolher outra instalação.
4. Confira **Configurações → Perfil local**. O campo Java com valor `java` procura primeiro o Temurin 21 incluído, depois `JAVA_HOME`, as entradas JavaSoft no Registro e o PATH. Para outra versão, use **Procurar…**, selecione `java.exe`, ajuste a RAM mínima/máxima e salve. Algumas versões de Minecraft e alguns mods exigem outra versão do Java. O servidor exige sua aceitação da [EULA do Minecraft](https://www.minecraft.net/eula).
5. Clique em **Iniciar** e acompanhe o **Console** até aparecer `Done`. Para ejetar o pendrive, clique em **Parar**, aguarde a conclusão do salvamento e o estado **Desligado**. Pare o agente Playit do CTSM, se estiver em uso. Feche o CTSM, aguarde cerca de 25 segundos para o supervisor ocioso sair e use a ejeção segura do Windows. Fechar a janela mantém um servidor em execução.

O ZIP leva Python x64, psutil, Qt para o processamento de ícones, o runtime Java e os binários Playit. Node e Rust só participam da compilação. O Tauri usa WebView2. O ZIP padrão usa o Evergreen disponível no Windows, e o workflow aceita o CAB oficial **Fixed Version x64** para gerar um pacote com runtime local em `runtime\webview2`. No Windows 10, o runtime fixo recente exige as permissões NTFS documentadas pela Microsoft. Onde faltarem essas permissões, use o Evergreen. [Distribuição e permissões do WebView2](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution).

O CTSM grava histórico, configurações, logs, backups e dados do WebView em `data\` ao lado de `CTSM.exe`. Propriedades e arquivos Minecraft ficam na pasta selecionada. Perfis e executáveis selecionados dentro da árvore do CTSM são gravados como caminhos relativos para acompanhar a mudança da letra da unidade. Seleções externas usam caminho absoluto. Os logs para diagnóstico incluem `data\bridge-poller.log`, `data\bridge-actions.log` e `data\<perfil>\events-live.log`.

## Playit

O pacote leva o daemon `playit\playitd.exe` e o cliente oficial. Por padrão, cada perfil usa sua própria sessão e o início automático fica desligado. Em **Configurações → Perfil local**, confira o caminho mostrado para `playit.toml`. Crie ou escolha um agente na conta Playit com um túnel Minecraft Java que aponte para `127.0.0.1` e para a porta do servidor. Coloque a credencial desse agente no arquivo `playit.toml`, no formato `secret_key = "CHAVE_DO_AGENTE"`. Crie a pasta indicada se necessário. Depois use **Iniciar agente** no CTSM. Se o daemon estiver aguardando credencial, pare e inicie o agente após salvar o arquivo. No modo compartilhado, o arquivo fica em `playit\playit.toml`. [Playit e o formato da credencial](https://github.com/playit-cloud/playit-agent/tree/v2.1.0).

Use um agente dedicado para o servidor portátil, especialmente se houver outro agente ativo com o mesmo cadastro. Guarde a credencial apenas na sua cópia e trate o pendrive como um dispositivo que contém essa credencial. Um volume exFAT não oferece ACLs por arquivo.

## Gerar o ZIP a partir do Gentoo

Coloque **o conteúdo deste diretório** na raiz de um repositório GitHub, incluindo `.github/workflows/windows-portable.yml`. Em **Actions → CTSM Windows Portable → Run workflow**, execute a compilação. Depois que o workflow passar, baixe o artefato **CTSM-Windows-Portable**, que contém `CTSM-Windows-Portable.zip`. O runner Windows compila o alvo `x86_64-pc-windows-msvc`, monta a distribuição e testa uma cópia dela. O workspace Gentoo serve para edição. A produção do executável é feita no runner Windows.

A opção `fabric_eula` baixa o launcher Fabric 1.21.1 e executa o teste em um mundo novo. Marque-a se aceitar a EULA do Minecraft para esse teste. A opção `webview2_cab_url` aceita o link oficial HTTPS do CAB Fixed Version x64, disponível na [página de downloads da Microsoft](https://developer.microsoft.com/en-us/microsoft-edge/webview2/). Os scripts de build também podem ser usados em um Windows x64 com PowerShell 7, ferramentas C++ do Visual Studio, Rust, Node 22, Python 3.13 x64 e um JDK Temurin 21 x64 em `JAVA_HOME`.

A distribuição conserva avisos de licença do Temurin, Python, wheels Python e Playit. O runtime Java mantém o diretório `legal` e seus binários podem ser substituídos. Para as dependências LGPL do Qt, consulte os avisos incluídos nos pacotes e o [código-fonte do Qt para Python](https://code.qt.io/cgit/pyside/pyside-setup.git/).

## Validação e limites

A compilação e os testes da tabela para Windows estão configurados no workflow. Esta entrega ainda não tem uma execução registrada em Windows.

| Ambiente | Cobertura |
| --- | --- |
| Gentoo, testes de regressão | Build TypeScript/Vite, testes do frontend, testes Python e Rust do caminho Linux. |
| Workflow Windows x64, teste padrão | Compilação e inicialização nativas, janela Tauri, chamada da interface ao poller, ponte com Python embarcado, caminhos com espaços, cadastro de outra pasta, persistência de configurações, comandos, logs, reinício, parada, RAM, leitura de TPS simulada, mods e backup. O teste usa um JAR simulador e um daemon Playit aguardando credencial. |
| Workflow Windows x64, opção Fabric | Substitui o JAR simulador pelo launcher Fabric oficial. Requer Internet e a opção `fabric_eula`. |
| Verificação manual pendente | Windows 10 e 11 em computador físico, seletor de pastas e de Java pela interface, segundo computador com outra letra de unidade, ejeção em NTFS/exFAT, jogador remoto, TPS com Spark real e túnel Playit autenticado. |

No Windows, use backup com Minecraft parado ou autorize a parada temporária pelo painel. O snapshot online Btrfs é específico da versão Linux. TPS do servidor Fabric usa as métricas do mod Spark, quando instalado. Notificações do painel aparecem na interface no Windows. O teste de caminho com espaços usa uma pasta local com layout de pendrive. A execução física em mídia removível exige a verificação manual acima.
