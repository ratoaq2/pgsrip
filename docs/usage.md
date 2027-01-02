# Usage details

This page gives the details that the [README](../README.md) does not show.

## Language data

Tesseract needs one `.traineddata` file for each subtitle language. pgsrip finds the languages of the
subtitles that it collected. Before it starts to rip, it downloads the files that tesseract does not have:

```text
$ pgsrip mymedia.mks
1 subtitle collected from 1 file
Downloading tesseract data for por...
Ripping subtitles  [####################################]  100%  mymedia.mks [3:pt-BR]
1 subtitle ripped from 1 file
```

pgsrip downloads each file one time only. Every later rip uses it again.

### Where pgsrip stores the data

pgsrip uses the first directory in this list that it can write to:

1. `--tesseract-dir`, or the `PGSRIP_TESSDATA_DIR` environment variable
2. the `TESSDATA_PREFIX` environment variable
3. the user cache directory:
   - Windows: `%LOCALAPPDATA%\pgsrip\tessdata`
   - macOS: `~/Library/Caches/pgsrip/tessdata`
   - Linux: `~/.cache/pgsrip/tessdata`

pgsrip never downloads a language that tesseract already has. Tesseract always uses the first data that it
finds for a language.

Tesseract cannot read a language when the tesseract program is not found, or when the data is not installed
and cannot be downloaded. The download is off, or it failed. The [default engine](#the-default-engine-auto) then
uses RapidOCR for the tracks in this language, and the [engine chain](#a-chain-of-ocr-engines) skips tesseract.

### Download options

| Option | Environment variable | What it does |
| --- | --- | --- |
| `--no-tesseract-download` | | Do not download. Use only the installed languages. |
| `--tesseract-repository fast` | `PGSRIP_TESSDATA_REPO=fast` | Download the smaller and faster models of [tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast). |
| | `PGSRIP_TESSDATA_URL` | Download from a mirror. Set the base URL of the mirror. |

The command line reads `PGSRIP_TESSDATA_DIR` and `PGSRIP_TESSDATA_REPO`. The Python library does not read them:
use `TesseractEngine(tessdata=Tessdata(data_dir=..., repository=...))` (`pgsrip.engines.tessdata`).

The default source is [tessdata_best](https://github.com/tesseract-ocr/tessdata_best). It gives the best OCR
quality.

### Install all languages manually

You can also install all languages before the first rip:

```bash
git clone https://github.com/tesseract-ocr/tessdata_best.git ~/tessdata_best
export TESSDATA_PREFIX=~/tessdata_best
```

The Docker image already contains all languages of `tessdata_best`.

## Select tracks

### Flags

A subtitle track can have flags. pgsrip knows these flags, in this order: `forced`, `sdh`, `cc`, `commentary`,
`descriptive`.

- `--with FLAG` rips only the tracks that have at least one of the given flags. Use `--with full` for a track
  that has no flag.
- `--without FLAG` does not rip a track that has one of the given flags.
- When a track matches both options, `--without` has priority.
- You can use each option more than one time.
- For a `.sup` or `.idx` file, the flags come from the file name, for example `mymedia.en.forced.sup`.

```bash
pgsrip --with forced --with full mymedia.mkv
pgsrip --without commentary mymedia.mkv
```

### VobSub files

A `.idx` file can contain more than one track. pgsrip rips each track to its own file, for example
`mymedia.en.srt` and `mymedia.es.srt`. The language of a track comes from its `id:` line in the `.idx` file. When
the `.idx` file has no language for a track, the language comes from the file name.

### Select the languages

`--language` selects the tracks of a language. A language with no country, script, or region selects all its
variants. A more precise language selects only the tracks that have each part that it names:

| Option | Selects | Does not select |
| --- | --- | --- |
| `-l fr` | `fr`, `fr-FR`, `fr-CA` | `en` |
| `-l fr-FR` | `fr-FR` | `fr`, `fr-CA` |
| `-l zh-Hant` | `zh-Hant`, `zh-Hant-TW` (with babelfish 0.7) | `zh`, `zh-Hans`, `zh-TW` |

Each variant is a different language in the file names and for `--one-per-language`. For example, `-l fr` writes
`movie.fr-FR.srt` and `movie.fr-CA.srt`. `-l und` selects the tracks with no language.

### One track or more for each language

By default, pgsrip keeps one track for each combination of language and file name flags. Thus, it rips a plain
English track and an SDH English track. SDH means subtitles for the deaf and hard of hearing. The `default` and
`original` flags are not in the file name: 2 tracks that differ only in these flags are duplicates.

- `--one-per-language` keeps only one track for each language. It ignores the flags.
- `--all` rips all the selected tracks. It does not remove duplicates.

### Filtered files

`--language` and `--age` remove some files from the rip. Use `-vv` to see these files.

## File names

pgsrip writes `<video>.<language>[.<flag>]*.<extension>`. The extension comes from `--format`, for example
`srt`. The flags come in the order of the [flags](#flags) list:

```text
movie.en.srt              a plain English track
movie.en.sdh.srt          a hearing-impaired English track
movie.pt-BR.forced.srt    a forced Brazilian Portuguese track
```

pgsrip reads the same format from the name of a `.sup` or `.idx` file. It also reads `hi` as the `sdh` flag, but only
after a language. When no language is before the flags and the first flag is `hi`, it is Hindi:

```text
movie.hi.sup              a plain Hindi track
movie.hi.sdh.sup          a hearing-impaired Hindi track
movie.en.hi.sup           a hearing-impaired English track
```

Two selected tracks of one media file can get the same name. Then pgsrip adds `.track<n>` to the name. The first
track keeps the plain name. pgsrip numbers each next track in order, for example `movie.en.srt` and
`movie.en.track2.srt`. The name is the same at each run. It does not change with the other tracks or with the
`.srt` files that are in the directory.

## Parallel processes

pgsrip runs more than one tesseract process at the same time. The default is the number of CPUs that pgsrip can
use, at most 4. Use `-w` to change it. For example, use `-w 16` on a large machine, or `-w 1` on a shared
machine.

A container with a CPU limit (`docker run --cpus`) shows all the CPUs of the host. Thus, set `-w` to the same
value as the limit.

`-w` applies to each OCR engine of a [chain](#a-chain-of-ocr-engines). `--tesseract-workers` overrides it for
tesseract only. For example, `-w 1 --tesseract-workers 4` runs 4 tesseract processes, and the next engine gets 1.

## OCR engines

pgsrip reads the text of the subtitle images with an OCR engine. pgsrip has 3 engines: tesseract,
[RapidOCR](#rapidocr), and [openai](#openai-compatible-engine) (a vision model). Other Python packages can add an
engine (see [Add an OCR engine](#add-an-ocr-engine)).

### The default engine: auto

With no `--engine`, pgsrip uses `--engine auto`. For each language, auto uses tesseract when tesseract can read
the language. Else it uses RapidOCR, when pgsrip has the `rapidocr` extra. Tesseract can read a language when the tesseract program is found, and the
data is installed or can be downloaded. Auto is not a [chain](#a-chain-of-ocr-engines): one engine reads all the
cues of a track, and a doubtful cue keeps its text.

When auto uses RapidOCR, pgsrip shows one line before the rip starts:

```text
tesseract not found: rapidocr reads en, de
Install tesseract-ocr and make sure that it is in the PATH
```

The `--tesseract-*` and `--rapidocr-*` options are valid with auto. Use `auto` alone: `--engine auto --engine
myocr` is an error. Plug-in engines are never part of auto. `pgsrip doctor` shows the engine of auto in the
`auto` line. When auto has an engine, a problem of tesseract or RapidOCR is not a `doctor` failure.

### RapidOCR

`--engine rapidocr` reads the text with the PaddleOCR models of [RapidOCR](https://github.com/RapidAI/RapidOCR),
on ONNX Runtime. It needs no program on the system. The `rapidocr` extra installs it:
`pip install "pgsrip[rapidocr]"`. The extra works on Windows (x64 and ARM64), macOS (Apple silicon), and Linux
with glibc 2.28 or later (x86_64 and aarch64). These are the platforms with ONNX Runtime wheels. On other
machines, for example macOS on Intel, and on Python 3.15, the extra installs nothing. On musl Linux (Alpine) and
older glibc, the install with the extra fails: install pgsrip without it. Without RapidOCR, `pgsrip doctor` shows
`rapidocr not installed`.

No environment marker can detect musl, so RapidOCR cannot be a normal dependency with a marker.

The engine reads these languages:

- PP-OCRv6 model: Afrikaans, Albanian, Basque, Bosnian, Catalan, Chinese, Croatian, Czech, Danish, Dutch,
  English, Estonian, Finnish, French, Galician, German, Hungarian, Icelandic, Indonesian, Irish, Italian,
  Japanese, Kurdish, Latin, Latvian, Lithuanian, Luxembourgish, Malay, Maltese, Maori, Norwegian, Occitan,
  Polish, Portuguese, Quechua, Romanian, Romansh, Slovak, Slovenian, Spanish, Swahili, Swedish, Tagalog,
  Turkish, Uzbek, Vietnamese, Welsh.
- PP-OCRv5 script models: Cyrillic, Arabic, Devanagari, Greek, Korean, Thai, Tamil, and Telugu languages. These
  models are not measured on subtitles.

The engine cuts each cue into text lines, and reads all the lines of a track in batches. It marks a cue as
doubtful when a character of the cue has a score below 90. The threshold never removes text.

| Option | Default | What it does |
| --- | --- | --- |
| `--rapidocr-threshold` | `90` | A cue with a character score below this value (0 to 100) is doubtful. |
| `--rapidocr-model` | `small` | PP-OCRv6 model: `tiny`, `small`, or `medium`. Japanese uses `small` in place of `tiny`. The PP-OCRv5 languages always use the `mobile` model. |
| `--rapidocr-border` | `4` | White border around each line, in pixels. |
| `--rapidocr-batch` | `6` | Text lines in one model call. |
| `--rapidocr-dir` | | Directory of the models. Also `PGSRIP_RAPIDOCR_DIR`. The default is the user cache directory (for example `~/.cache/pgsrip/rapidocr`). |
| `--no-rapidocr-download` | | Do not download models. Use only the models in the directory. |
| `--rapidocr-workers` | `-w` | Number of ONNX Runtime threads. |

Before the rip starts, pgsrip downloads the model of each language that it collected (about 20 MB for the
small model). RapidOCR checks the SHA256 of each model. When a model cannot be loaded, the engine cannot read
its languages, and the chain skips it for those tracks.

### OpenAI-compatible engine

> [!WARNING]
> This engine is experimental. Its options and its behavior can change in a later version.

`--engine openai` reads the subtitle images with a vision model behind an API that is compatible with the OpenAI
Chat Completions API. llama.cpp, Ollama, vLLM, LM Studio, and OpenAI have this API. For example, with llama.cpp and
GLM-OCR on the local machine:

```bash
llama-server -hf ggml-org/GLM-OCR-GGUF -np 4
pgsrip --engine openai --openai-url http://127.0.0.1:8080/v1 --openai-workers 4 mymedia.mkv
```

| Option | Default | What it does |
| --- | --- | --- |
| `--openai-url` | | Base URL of the API. Necessary for `--engine openai`. |
| `--openai-model` | | Model name, when the server needs one. |
| `--openai-api-key` | | API key. Also `PGSRIP_OPENAI_API_KEY`. |
| `--openai-timeout` | `300` | Seconds to wait for one answer. |
| `--openai-prompt` | see `pgsrip rip --help` | Text that goes with each image. pgsrip replaces `{language}` with the language name of the track, or with `unknown`. |
| `--openai-max-tokens` | `512` | Maximum number of tokens of one answer. |
| `--openai-temperature` | `0` | Sampling temperature of the model (0 to 2). |
| `--openai-extra-body` | | JSON object that pgsrip adds to each request. See below. |
| `--openai-border` | `20` | White border around each image, in pixels. |
| `--openai-workers` | `-w` | Number of requests that run at the same time. Set it to the number of parallel slots of the server (`-np` for llama-server). |
| `--openai-request-per` | `line` | `line`: one request for each text line of a subtitle image. `cue`: one request for each subtitle image. |

pgsrip sends one request for each text line of each subtitle image. Small OCR models, for example GLM-OCR,
join the lines of a sentence. One request for each line keeps the line breaks correct. The engine can read all
languages. It gives no confidence, and it marks no cue as doubtful.

Some models think before they answer, for example Qwen3. Thinking makes each request slow, and it can use all
the tokens of `--openai-max-tokens` before the text comes. The field that turns it off is different for each
server, so pgsrip does not send one. Use `--openai-extra-body`, or `extra_body` in the `openai` section of a
configuration file:

```yaml
openai:
  extra_body:
    chat_template_kwargs: {enable_thinking: false}  # llama.cpp (with --jinja) and vLLM
    # think: false                                  # Ollama
```

A key of the extra body replaces the key of pgsrip with the same name, for example `max_tokens`.

When a request fails, pgsrip does not write the subtitle file of that track. When the API does not answer at all,
pgsrip stops before it rips. `pgsrip doctor` shows the URL and the model. It does not send a request.

A vision model is slow without a GPU.

### A chain of OCR engines

Use `--engine` more than one time to make a chain:

```bash
pgsrip --engine tesseract --engine openai --openai-url http://127.0.0.1:8080/v1 mymedia.mkv
```

The first engine reads all the cues. Each next engine reads only these cues:

- The cues that the engines before it could not read.
- The cues that the engine before it is not sure of ("doubtful" cues).

Tesseract marks a cue as doubtful when a word of the cue has a confidence below 80. `--tesseract-threshold`
changes this value (0 to 100). A higher value sends more cues to the next engine. When the next engine gives no
text for a cue, pgsrip keeps the tesseract text.

Two more options change how tesseract reads (see `docs/ocr_batching.md`). `--tesseract-confidence` (0 to 100,
default 65) is the word confidence that the first pass accepts. The next passes go lower, down to 0.
`--tesseract-width` (10240 to 31744, default 31744) is the maximum width in pixels of each image that goes to
tesseract.

pgsrip skips an engine of the chain for a track in a language that the engine cannot read. It shows one line for
each such engine before the rip starts. When no engine of the chain can read the language, the track fails.

A [configuration file](../README.md#configuration-file) can also set the chain and the engine options:

```yaml
engine:
  - tesseract
  - openai
tesseract:
  threshold: 90
openai:
  url: http://127.0.0.1:8080/v1
  api_key: mysecretkey
  workers: 1
```

### Add an OCR engine

A Python package can add an OCR engine. Declare an entry point in the `pgsrip.engines` group. Its value is the
engine class:

```toml
[project.entry-points."pgsrip.engines"]
myocr = "myocr.engine:MyEngine"
```

The class declares its options, and creates the engine from their values (see `OcrEngineFactory` in
`pgsrip/engines/base.py`):

```python
import click

from pgsrip.engines.base import OcrEngine, OcrEngineFactory
from pgsrip.plugin import PluginOption


class MyEngine(OcrEngine, OcrEngineFactory):
    options = (
        PluginOption('model', click.Choice(['small', 'large']), default='small', help='Model to use.'),
        PluginOption('url', required=True, envvar='MYOCR_URL', help='URL of the server.'),
        PluginOption('gpu', flag=True, help='Use the GPU.'),
        PluginOption('workers', click.IntRange(1, 50), help='Number of jobs that run in parallel.'),
    )

    @classmethod
    def from_settings(cls, settings):
        return cls(settings['model'], settings['url'], settings['gpu'], workers=settings['workers'])

    @classmethod
    def check(cls, settings):
        return []
```

pgsrip makes a command line option from each declared option, with the engine name as prefix:
`--myocr-model`, `--myocr-url`, `--myocr-gpu/--no-myocr-gpu`, and `--myocr-workers`. An option named
`workers` with no value gets the `-w` value, or `None`. A configuration file sets the options in a section:

```yaml
myocr:
  model: large
  url: http://127.0.0.1:8080
```

- The value of a `required` option is necessary only when the engine is in `--engine`.
- Each option declares its `default`. The help shows it when it is not `None`.
- An `envvar` option also reads this environment variable. The help shows it. The engine does not read the
  environment itself.
- The `--myocr-*` options on the command line need `--engine myocr`.
- `from_settings` raises `ValueError` when a value is wrong: pgsrip shows it as a usage error.

pgsrip loads every plug-in class when it starts, also for `pgsrip --help`. Import the large libraries of the
engine (for example onnxruntime) only in its methods. A plug-in that cannot be loaded is left out, with a
warning.

The engine has 3 methods (see `OcrEngine` in `pgsrip/engines/base.py`):

- `prepare(languages, reporter)`: get ready before the rip starts. Raise `pgsrip.engines.base.OcrError`
  when the engine cannot rip at all.
- `supports(language)`: `True` when the engine can read this language. pgsrip calls it after `prepare`. When
  it returns `False`, pgsrip skips the engine for the tracks in this language.
- `recognize(items, language, debug_dir)`: return one `pgsrip.engines.base.Reading(text, confidence,
  doubtful)` for each item, in the same order. Do not change the items. `text=None` leaves the item for the
  next engine of the chain. `doubtful=True` when the text can be wrong. `confidence` is from 0 to 1, or
  `None`. `debug_dir` is a directory for the debug files, or `None` without `--keep-temp-files`. Raise
  `OcrError` when the engine fails: pgsrip then writes no subtitle file for that track.

The built-in plug-ins subclass their Protocols, so mypy checks their methods. Subclass `OcrEngine` to get the
default `engine_for(language)`: the engine itself when it supports the language, else `None`. Override `engine_for` only when the engine sends a track to another engine. A class
that does not subclass `OcrEngine` must also write `engine_for`.

The class must have a `check(settings)` classmethod. It returns a list of `pgsrip.diagnostics.Check`, or
`[]`. `pgsrip doctor` shows the checks of all engines, and the debug log shows the checks of the engines in
`--engine`. A check must not fail when an option has no value: show `not set`.

Use the engine by name, alone or in a chain. A plug-in cannot replace a built-in engine.

## Post-processors

pgsrip rips the image subtitles as they are. It corrects the OCR errors, but it does not clean the text: speaker
labels, sound descriptions, lyrics, and ads stay.

After the chain of OCR engines, a chain of post-processors changes the text of the cues of the track. The
default post-processor is cleanit. For example, `l'm` becomes `I'm`. Its OCR rules also replace typographic
characters: `…` becomes `...`, and curly quotes become straight quotes. Other Python packages
can add a post-processor (see [Add a post-processor](#add-a-post-processor)).

To clean the text too, use the `default` tag of cleanit:

```bash
pgsrip --cleanit-tag default mymedia.mkv
```

Use `--post-processor` more than one time to make a chain. Each post-processor gets the cues of the one before
it:

```bash
pgsrip --post-processor cleanit --post-processor myfix mymedia.mkv
```

`--no-post-processor` keeps the text of the OCR engines.

pgsrip leaves out the cues that have no text at the end of the chain.

### cleanit options

- `--cleanit-config`: a cleanit rules file. Its rules are added to the rules of cleanit. pgsrip uses a rule only
  when the rule has one of the selected tags, or no tag.
- `-t`, `--tag`, or `--cleanit-tag`: a rule tag to use. The default is `ocr`. Use it more than one time for more
  tags. Your tags replace the default: add `ocr` to keep the OCR rules.

| Tag | What it does |
| --- | --- |
| `ocr` | Corrects common OCR errors. |
| `tidy` | Corrects spaces, dashes, and punctuation. |
| `no-sdh` | Removes sound descriptions and speaker names. Use it with `tidy`, which removes the dashes that stay. |
| `no-lyrics` | Removes song lyrics. |
| `no-spam` | Removes ads and credits. |
| `no-style` | Removes font style tags, for example `<i>`. |
| `minimal` | `ocr` and `tidy`. |
| `default` | All the rules except `no-style`. |
| `all` | All the rules. |

The [cleanit documentation](https://github.com/ratoaq2/cleanit#rule-tags) has examples.

A [configuration file](../README.md#configuration-file) can also set the chain and the cleanit options:

```yaml
post_processor:
  - cleanit
  - myfix
cleanit:
  config: /data/cleanit.yml
  tag:
    - ocr
    - tidy
    - no-sdh
    - no-spam
```

### The cues as JSON

Each run has one temporary directory `pgsrip-XXXX` in the system temporary directory. It holds one directory for
each track, for example `mymedia.en-XXXX`. With `--keep-temp-files`, pgsrip keeps them, and it writes 2 files in
the directory of each track:

- `ocr.json`: the cues after the chain of OCR engines.
- `cues.json`: the cues after the chain of post-processors.

Each cue has its `index`, `start`, `end`, `text`, `confidence` (0 to 1, or `null`), `doubtful`, and `engine`
(the class name of the engine that read it). `seconds` gives the time of each OCR engine for the track.

### Add a post-processor

A Python package can add a post-processor. Declare an entry point in the `pgsrip.postprocessors` group. Its
value is the post-processor class:

```toml
[project.entry-points."pgsrip.postprocessors"]
myfix = "myfix.postprocessor:MyFix"
```

The class declares its options like an [OCR engine](#add-an-ocr-engine), with `PluginOption`. pgsrip makes
the `--myfix-*` options and reads the `myfix` section of a configuration file. `from_settings` gets the
settings, and `check` gives the lines of `pgsrip doctor` (see `PostProcessorFactory` in
`pgsrip/postprocessors/base.py`). Raise `ValueError` when a value is wrong: pgsrip shows it as a usage
error.

```python
from pgsrip.plugin import PluginOption
from pgsrip.postprocessors.base import PostProcessor, PostProcessorFactory


class MyFix(PostProcessor, PostProcessorFactory):
    options = (PluginOption('model', default='small', help='Model to use.'),)

    @classmethod
    def from_settings(cls, settings):
        return cls(settings['model'])

    @classmethod
    def check(cls, settings):
        return []

    def process(self, cues, track):
        for cue in cues:
            if cue.text and cue.doubtful:
                cue.text = self.fix(cue.text, cue.item.image)
        return cues
```

`process(cues, track)` gets all the cues of one track and the `Track` (id, name, language, flags), and returns
the new list (see `PostProcessor` in
`pgsrip/postprocessors/base.py` and `Cue` in `pgsrip/cue.py`). It can change, remove, add, or merge cues. A
cue with `text=None` was not read by any engine. `cue.item` gives the subtitle image. An error stops the track:
pgsrip then writes no subtitle file for that track.

The class can also have a `check(settings)` classmethod, like an OCR engine. `pgsrip doctor` shows the checks of
all post-processors.

A post-processor cannot replace `cleanit`, and cannot have the name of an OCR engine.
