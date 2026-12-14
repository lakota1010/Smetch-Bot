# Add your first Smetch Bot command

Start with a small command the club would enjoy using. You can submit a change without access to the live bot or league data.

## 1. Fork and create a branch

[Fork Smetch-Bot](https://github.com/lakota1010/Smetch-Bot/fork) under your own GitHub account. Clone **your fork** and create a branch. Replace `YOUR-USERNAME` below with your account name.

```sh
git clone https://github.com/YOUR-USERNAME/Smetch-Bot.git
cd Smetch-Bot
git switch -c add-hello
```

Follow the [offline setup](README.md#try-the-bot-offline) to install the development tools.

## 2. Make a module

Copy [examples/hello.py](examples/hello.py) to `app/modules/hello.py`. In [app/modules/__init__.py](app/modules/__init__.py), import it and add it to the tuple alongside the existing modules.

```python
from . import ccl, hello

MODULES = (hello, ccl)
```

This example creates `/hello club`. Give your module and commands unique names, change the description and reply, and keep the registry in sync with your filename. Reserve `/help` for the directory. A group holds direct slash commands. Every module exports `async def setup(access, resources)` and returns a list of instantiated groups.

- `default_access = "member"` allows everyone in the configured server. Omitting it defaults to bot administrators. Override a command with `extras={"access": "admin"}` on its decorator. The same rules filter help and check invocation.
- Use `await reply(i, content=...)` for a private reply with mentions disabled. Defer slow work with `await i.response.defer(ephemeral=True, thinking=True)`. Keep blocking calls off the event loop.
- Recheck access in autocomplete handlers, buttons and modals. For example, call `self.access.authorize(actor(i), "admin")` with `actor` from `app.ui`. Return no autocomplete suggestions on denial.
- Keep any settings, dependencies and storage in your module. Register cleanup with `resources.callback(...)` or `resources.push_async_callback(...)`. See [how modules work](docs/ARCHITECTURE.md).

## 3. Exercise the command

Start with [the offline example test](tests/test_host.py). Copy the example test for your module, import your module from `app.modules`, and check the response, visibility in help, and access denial. Keep the original test for the starter example. Test any new failure cases with mocked services and synthetic data.

```sh
python -m pytest -q --ignore=tests/ccl
python -m ruff check .
python -m ruff format --check .
```

For changes to shared behavior or CCL, also run the [full suite](README.md#try-the-bot-offline). Never include tokens, server identifiers, real player names, private links, databases or backups in commits, logs or screenshots.

## 4. Push to your fork and open a pull request

Adjust the file names below to match your command and tests.

```sh
git add app/modules/hello.py app/modules/__init__.py tests/test_host.py
git diff --cached
git commit -m "Add a club greeting command"
git push -u origin add-hello
```

Choose **Contribute → Open pull request** in your fork. Target `lakota1010/Smetch-Bot` on `main`. Include a sample invocation and response, who can use it, and the tests you ran. Mention any new external service, permission, dependency or ongoing cost.

## 5. Check the results

Open the pull request's **Checks** tab. [PR checks](.github/workflows/pr-checks.yml) runs when you open or reopen a PR and when you push new commits. GitHub may ask a maintainer to approve a first-time contributor's run. Resolve merge conflicts if GitHub cannot start the checks.

| Check | What it verifies |
| --- | --- |
| Ruff lint and format | Code quality and formatting across the repository. |
| Core tests (ubuntu-latest) | The host and example work without league dependencies. |
| Full tests (ubuntu-latest and windows-latest) | All modules, including CCL, work on both platforms. Each platform reports separately. |

Select a failed job and expand the failed step to see its output. Use the commands in [Exercise the command](#3-exercise-the-command) to reproduce failures with Python 3.12. Push fixes to the same branch. The new run replaces any unfinished run for that PR.

Maintainers review PRs before enabling them. Python modules run in the bot process and share its privileges. Review imports, dependencies and setup code as well as command handlers. Run untrusted changes in an isolated environment without secrets or a production data volume.
