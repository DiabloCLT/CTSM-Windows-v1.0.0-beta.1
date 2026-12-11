# CT Server Manager (CTSM)

**Versão:** 1.0.0-beta.1  
**Plataforma:** Windows 10/11 (x64)  
**Status:** Beta Experimental

## Sobre o projeto

O **CT Server Manager (CTSM)** é uma aplicação desktop desenvolvida para simplificar a administração de servidores Minecraft.

Construído com **Tauri, React e Python**, o CTSM oferece uma interface gráfica centralizada para inicialização, monitoramento, configuração e gerenciamento de servidores, reduzindo a necessidade de interação direta com o terminal.

Esta versão representa o primeiro port experimental do CTSM para Windows, originalmente desenvolvido para Linux.

## Funcionalidades

- **Gerenciamento do servidor:** inicialização, desligamento e reinicialização.
- **Console integrado:** visualização de logs em tempo real e execução de comandos.
- **Monitoramento:** acompanhamento do consumo de CPU, memória RAM e desempenho do servidor.
- **Gerenciamento de jogadores:** acompanhamento dos jogadores conectados e ferramentas administrativas.
- **Gerenciamento de mods:** acesso e administração dos arquivos de mods.
- **Configurações:** gerenciamento de parâmetros do servidor e alocação de memória.
- **Backups:** recursos para gerenciamento de cópias de segurança.
- **Integração com Playit:** suporte a túneis para acesso externo.
- **Portabilidade:** execução sem necessidade de instalar Python, Node.js ou Rust.

Algumas funcionalidades ainda dependem de validação na plataforma Windows.

## Requisitos

| Componente | Requisito |
|---|---|
| Sistema operacional | Windows 10/11 |
| Arquitetura | x64 |
| Java | Versão compatível com o servidor Minecraft |
| Memória RAM | Conforme os requisitos do servidor |
| WebView2 | Runtime Evergreen ou runtime incluído na distribuição |
| Internet | Necessária para funcionalidades online e Playit |

## Instalação

1. Acesse a seção **Releases** do repositório.
2. Baixe `CTSM-Windows-Portable.zip`, quando disponível.
3. Extraia o conteúdo completo para um diretório de sua preferência.
4. Coloque os arquivos do servidor Minecraft na pasta `minecraft-server`, ao lado do executável.
5. Execute `CTSM.exe`.
6. Configure o Java e os parâmetros de inicialização, se necessário.

**Importante:** não execute o aplicativo diretamente de dentro do arquivo ZIP.

## Estrutura de execução

```text
CTSM-Windows-Portable/
├── CTSM.exe
├── minecraft-server/
│   ├── server.jar
│   ├── mods/
│   ├── config/
│   ├── world/
│   └── server.properties
└── ...
```

A estrutura exata pode variar conforme o empacotamento.

## Compilação

A versão Windows utiliza um workflow do GitHub Actions para compilação e empacotamento.

Para gerar uma distribuição:

1. Acesse a aba **Actions**.
2. Selecione **CTSM Windows Portable**.
3. Execute **Run workflow**.
4. Aguarde a conclusão do processo.
5. Baixe o artefato `CTSM-Windows-Portable`.

O workflow inclui verificações automatizadas e pode executar testes com um ambiente Fabric descartável, quando configurado.

## Estado de desenvolvimento

A versão `1.0.0-beta.1` é uma distribuição experimental e não deve ser considerada estável.

**Validações realizadas no ambiente Linux:**

- Compilação do frontend.
- 4 testes de frontend aprovados.
- 85 testes Python aprovados.
- 6 testes Rust aprovados.
- Teste de inicialização e encerramento com servidor Java simulado.
- Teste de execução em diretórios contendo espaços.

**Validações pendentes:**

- Execução nativa completa no Windows.
- Testes com servidor Minecraft Fabric real.
- Execução diretamente de dispositivos USB.
- Integração com Playit autenticado.
- Verificação de compatibilidade em diferentes instalações do Windows.

A aprovação dos testes automatizados não garante ausência de problemas durante a execução.

## Segurança e integridade dos dados

Recomenda-se realizar backups completos dos mundos e arquivos de configuração antes de utilizar versões beta.

Não utilize a mesma pasta de mundo simultaneamente em diferentes instâncias do servidor.

O CTSM é uma ferramenta independente e não possui afiliação oficial com a Mojang Studios ou a Microsoft.

## Tecnologias

- **Tauri:** aplicação desktop e integração com o sistema operacional.
- **React:** interface gráfica.
- **Python:** supervisão e gerenciamento do servidor.
- **Rust:** componentes nativos da aplicação.
- **GitHub Actions:** testes, compilação e distribuição.

## Licença

Este projeto é distribuído conforme os termos definidos no arquivo [LICENSE](LICENSE).

## Autor

**DiabloCLT**

Projeto: CT Server Manager  
Versão Windows: `v1.0.0-beta.1`
