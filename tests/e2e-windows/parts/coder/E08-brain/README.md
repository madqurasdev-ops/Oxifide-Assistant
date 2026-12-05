# E08 — Мозги: локальные навыки, режим без ключей, ключи по одному, Ollama

Проверка модуля Мозгов (`va_brain`) по MCP stdio. Предназначена для ПК MadQura (Windows),
запускается и на Linux. Ключи в отчёт и в консоль **не печатаются** — только «задан / не задан».

Целевой код: коммит **8139105** (Ollama + честный ответ без ключей) поверх **7484f27** (локальные навыки)
на базе `int/contracts-memory-ci`. Оба коммита должны уже быть в той копии репо, которую вы проверяете
(после слияния веток `core/brain-ollama-nokeys-on-int` / `core/brain-local-skills-on-int`).
Без 8139105 шаг E08-06 (`finish_reason=no_provider`) не пройдёт.

## Что нужно на ПК

- Windows 10/11, Python **3.11** (`py -3.11`).
- Клон репозитория Oxifide-Assistant с установленными venv модулей:
  `scripts\setup_dev.sh` или эквивалент, чтобы существовал `modules\brain\.venv\Scripts\python.exe`.
- Этот каталог `E08-brain` (рядом лежит `..\common\mcp_stdio.py`) — его можно положить куда угодно,
  путь к репо передаётся параметром.
- Облачные ключи и Ollama **не обязательны** для основного прогона. Без них шаги E08-07…E08-10 будут SKIP,
  итог — `PARTIAL` (это нормальный проход). Чтобы проверить ключи или Ollama, задайте переменные окружения
  *до* запуска (см. ниже).

## Как запустить

Из PowerShell 5.1 или 7 (файл в UTF-8 с BOM):

```powershell
# Репо, например: C:\src\Oxifide-Assistant
$env:VA_REPO = "C:\src\Oxifide-Assistant"
Set-Location <путь>\E08-brain
.\E08-brain.ps1 -RepoRoot $env:VA_REPO
# или:
py -3.11 .\e08_brain.py --repo C:\src\Oxifide-Assistant --out .\results
```

Параметры обёртки: `-RepoRoot`, `-Python` (если `py -3.11` не в PATH), `-OutDir`.
Скрипт сам стартует `modules\brain\.venv\...\python.exe -m va_brain`. Код выхода: `1`, если есть хотя бы один FAIL; `0`, если только PASS и/или SKIP (итог PASS или PARTIAL).

Linux (проверка набора):

```bash
python3.11 e08_brain.py --repo /path/to/Oxifide-Assistant --out ./results
```

### Дополнительные проверки (по желанию)

Задать *до* запуска, значения в лог не попадают:

| Переменная | Шаг |
|---|---|
| `NVIDIA_API_KEY` | E08-07 |
| `GEMINI_API_KEY` | E08-08 |
| `OPENROUTER_API_KEY` | E08-09 |
| `OLLAMA_BASE_URL` (например `http://127.0.0.1:11434/v1`), опционально `OLLAMA_MODEL` | E08-10 |

Ключи проверяются **по одному**: для каждого заданного ключа поднимается отдельный процесс Мозгов, остальные ключи в нём пустые.

## Шаги, ожидаемое, pass/fail

| ID | Что спрашиваем / делаем | PASS | FAIL |
|---|---|---|---|
| E08-01 | `tools/list` | Есть тулы `complete` и `providers.status` | Нет тулов, процесс не стартовал |
| E08-02 | «Который час?» | `provider=local`, `model=skill:time`, в `skill.display` время ОС ± 2 мин | Другой provider, нет времени, расхождение больше 2 мин |
| E08-03 | «Какое сегодня число?» | `skill.name=date`, в display день и год ОС | Не дата или другая дата |
| E08-04 | «Поставь таймер на 5 минут» | `skill.name=timer`, `actions[0]={type:timer.start, seconds:300, fire_text}` | Нет действия или не 300 с. Сам отсчёт живёт в хосте, этот шаг проверяет только контракт навыка |
| E08-05 | «Сколько будет 2 плюс 2?» | `skill.name=calc`, в тексте «четыре» или в display `= 4` | Неверный ответ или ушло в LLM |
| E08-06 | Без ключей: «Расскажи про себя» | `provider=none`, **`finish_reason=no_provider`**, `skill.name=brain_not_configured`, фраза в характере (есть «Мозги» и «ключ»), без `AllProvidersFailed` / traceback, без секретов | Сырая ошибка, падение, нет `no_provider`, утечка ключа |
| E08-07…09 | Если задан соответствующий ключ | У этого провайдера `has_key=true`, у других облачных — нет; `complete` либо отвечает этим провайдером, либо честно `no_provider` (невалидный ключ / сеть); значение ключа нигде в ответе нет | `has_key` неверный, падение, утечка значения ключа |
| E08-10 | Если задан `OLLAMA_BASE_URL` | `ollama` есть в `providers.status`; `complete` отвечает `provider=ollama` **или** честный `no_provider` + `brain_unavailable` (Ollama не запущена) | Нет провайдера, сырая ошибка, утечка |

Итог в `results/E08-brain.txt` и `results/E08-brain.json`:

- **PASS** — все шаги PASS (все опциональные ключи/Ollama тоже были заданы и прошли).
- **PARTIAL** — обязательные шаги (E08-01…06) PASS, опциональные SKIP. Так выглядит прогон без ключей — это успех набора.
- **FAIL** — есть хотя бы один FAIL. Смотрите строку шага и `results/brain-*.stderr.log`.

## Замечания

- Контракты не меняются: навыки и «Мозги не настроены» живут внутри тула `complete`, поле `skill` — расширение ответа.
- Таймер модуль только описывает (`timer.start`). Срабатывание через хост проверяет опциональный `hostcheck/` (см. ниже).

## Опционально: проверка хоста (`hostcheck/`)

C# программа прогоняет настоящий `AssistantPipeline` без ключей: навык времени, таймер (событие `TimerFired` в хосте), отмена таймера, «Расскажи про себя» → «Мозги не настроены». Это не заменяет `e08_brain.py`, а проверяет стык модуля с хостом. Нужен .NET 8 SDK.

Корень репо **не зашит**. Его задают так (первый найденный вариант):

1. MSBuild: `dotnet build -p:RepoRoot=C:\src\Oxifide-Assistant`
2. Переменная окружения `VA_REPO_ROOT` (при сборке и при запуске)
3. Аргумент запуска `--repo` (если не задан — ещё `VA_REPO`)
4. Поиск вверх от текущей папки (и при сборке — ещё от `.csproj`) до каталога, в котором есть `host/` и `modules/`

PowerShell 5.1 / 7 на Windows:

```powershell
$repo = "C:\src\Oxifide-Assistant"          # копия с коммитом 8139105
$proj = "<путь>\E08-brain\hostcheck\HostCheck.csproj"

# Сборка с явным путём:
dotnet build $proj -p:RepoRoot=$repo

# Сборка без -p: из корня репо или с VA_REPO_ROOT
$env:VA_REPO_ROOT = $repo
dotnet build $proj

# Запуск (таймер по умолчанию 10 с; для быстрой проверки можно 2):
dotnet run --project $proj -p:RepoRoot=$repo -- --repo $repo --timer-seconds 5
# если текущая папка — корень репо, --repo и -p:RepoRoot можно не указывать:
Set-Location $repo
dotnet run --project $proj -- --timer-seconds 5
```

Успех: в последней строке stdout JSON со `"status":"PASS"` у шагов E08-H1…H4; код выхода `0`. Если хотя бы один шаг FAIL — код выхода `1` (тот же принцип, что у `e08_brain.py`: FAIL → 1, только PASS и/или SKIP → 0). Ошибка при разрешении корня репо или на старте (неверный `--repo`, `VA_REPO_ROOT`, путь к файлу вместо папки) тоже даёт JSON со шагом `E08-H0` FAIL (`reason`: `repo_not_found` или `startup_error`) и код выхода `1`, без необработанного исключения. Временный `VA_DATA_DIR` после прогона удаляется, память пользователя не трогается. venv Личности и Памяти необязательны (тогда контекст собирается упрощённо).
