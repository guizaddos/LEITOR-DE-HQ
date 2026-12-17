# Leitor de HQ

Leitor de quadrinhos digitais para Windows, em Python (tkinter).

## Formatos suportados
- `.cbz` (ZIP) e `.pdf`: funcionam direto.
- `.cbr` (RAR) e `.cb7` (7z): precisam do [7-Zip](https://www.7-zip.org/) instalado
  (para `.cbr`, o WinRAR ou o `unrar.exe` também servem).

O formato é reconhecido pelo conteúdo, então um `.cbr` que na verdade é ZIP abre normalmente.

## Uso

Baixe o `LeitorDeHQ.exe` na página de *Releases* deste repositório (não precisa
do Python). Dê dois cliques nele ou associe os arquivos de quadrinhos a ele no
Windows. A tela inicial mostra os quadrinhos
recentes; clique num deles para continuar de onde parou. O botão direito
permite tirá-lo da lista.

Pelo código:

```bash
pip install -r requirements.txt
python cbr_reader.py "caminho/para/gibi.cbr"
```

## Controles

| Ação | Como |
| --- | --- |
| Virar a página | `←` `→`, `Page Up` / `Page Down` ou a roda do mouse no fim da página |
| Ler em sequência | `Espaço` desce uma tela e passa de página; `Shift+Espaço` volta |
| Primeira / última página | `Home` / `End` |
| Rolar | roda do mouse, `↑` `↓` ou arrastar com o botão esquerdo |
| Ir para uma página | digite o número na barra e tecle `Enter` |
| Zoom | `+` `-`, `Ctrl` + roda do mouse; `Ctrl+0` volta a 100% |
| Modo (única, dupla, contínuo) | `Ctrl+M` |
| Ajuste (página inteira ou largura) | `L` |
| Mangá (direita para a esquerda) | `M` |
| Miniaturas | `T` |
| Tela cheia | `F11`; encoste o mouse no topo para ver a barra; `Esc` sai |
| Abrir arquivo | `Ctrl+O` |

O zoom é mantido ao virar a página. Modo, ajustes e tamanho da janela são
lembrados na próxima vez.

## Onde ficam os dados
- `cache/`, ao lado do programa: páginas extraídas dos `.cbr` e `.cb7`, para
  reabrir na hora. Limite de 10 GB; os usados há mais tempo saem primeiro. Pode
  ser apagada com o programa fechado. Se a pasta do programa não permitir
  gravação, o cache vai para `%LOCALAPPDATA%\CBRReader`.
- `%APPDATA%\CBRReader`: progresso de leitura, preferências e capas.

## Desenvolvimento
- `cbr_reader.py`: ponto de entrada
- `leitor/archive.py`: formatos de arquivo, extração e cache
- `leitor/renderer.py`: preparo das páginas em segundo plano
- `leitor/view.py`: área de leitura (posição, zoom, rolagem)
- `leitor/app.py`, `home.py`, `thumbs.py`, `widgets.py`: interface
- `leitor/state.py`, `paths.py`: progresso, preferências e pastas
- `ferramentas/gerar_icone.py`: desenha o `icon.ico`

Testes:

```bash
python -m unittest discover tests
```

Gerar o `.exe` de novo (feche o programa antes; o arquivo da raiz é substituído):

```bash
pip install pyinstaller
python -m PyInstaller --noconfirm --distpath . LeitorDeHQ.spec
```
