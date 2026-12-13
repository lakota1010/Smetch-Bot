import discord

from app.errors import UserError
from app.ui import actor, reply, safe, text_file
from app.ui import report_error as shared_error

from .presentation import assignment_payload, stats_payload, status_text
from .roster import suggested_names


def recovery_hint(error):
    if isinstance(error, discord.NotFound):
        message = "This interaction or message expired. Use /pods status for fresh controls."
    elif isinstance(error, discord.HTTPException):
        message = "Discord could not complete this request. Check /pods status before retrying."
    elif isinstance(error, TimeoutError):
        message = "The operation timed out. Check /pods status, then cancel and retry if needed."
    else:
        message = "The operation failed. Check /pods status and contact an administrator if it repeats."
    return message


async def report_error(i, error):
    await shared_error(i, error, hint=recovery_hint)


class Actions(discord.ui.View):
    def __init__(self, service, owner=None, admin=False):
        super().__init__(timeout=600)
        self.service, self.owner, self.admin = service, owner, admin

    async def interaction_check(self, i):
        try:
            a = actor(i)
            self.service.authorize(a, "admin" if self.admin else "organizer")
            if self.owner and a.user != self.owner and not a.roles & self.service.config.admin_roles:
                raise UserError(
                    "Only the initiating organizer or a bot administrator can use these controls."
                )
            return True
        except Exception as exc:
            await report_error(i, exc)
            return False

    def button(self, label, callback, style=discord.ButtonStyle.secondary, row=None, disabled=False):
        item = discord.ui.Button(label=label, style=style, row=row, disabled=disabled)

        async def run(i):
            try:
                await callback(i)
            except Exception as exc:
                await report_error(i, exc)

        item.callback = run
        self.add_item(item)
        return item

    async def on_error(self, i, error, item):
        await report_error(i, error)


class TextModal(discord.ui.Modal):
    def __init__(self, title, label, callback, paragraph=False, max_length=100):
        super().__init__(title=title, timeout=600)
        self.callback = callback
        self.field = discord.ui.TextInput(
            style=discord.TextStyle.paragraph if paragraph else discord.TextStyle.short, max_length=max_length
        )
        self.add_item(discord.ui.Label(text=label, component=self.field))

    async def on_submit(self, i):
        try:
            await i.response.defer(ephemeral=True, thinking=True)
            await self.callback(i, str(self.field))
        except Exception as exc:
            await report_error(i, exc)

    async def on_error(self, i, error):
        await report_error(i, error)


class SessionView(Actions):
    def __init__(self, service, s, page=0, query="", edit=False):
        super().__init__(service, s["owner"])
        self.s, self.page, self.query = s, page, query
        d = s["data"]
        if s["status"] in ("resolving", "confirming"):
            self.button("Correct a roster mapping", self.edit_names, row=2)
        if edit:
            self.add_names(d["roster"], self.reopen, page, "Choose registration name to review")
        elif s["status"] == "resolving":
            incoming = next(p for p in d["roster"] if p not in d["resolved"])
            names = suggested_names(incoming, d["historical_names"], query)
            self.add_names(names, self.select_identity, page, "Select historical identity (suggestions only)")
            self.button("Search historical names", self.search, row=2)
            self.button("Mark as new", self.mark_new, row=2)
        elif s["status"] == "confirming":
            self.button("Confirm & Generate", self.generate, discord.ButtonStyle.success)
        elif s["status"] == "draft":
            self.button("Publish Pods", self.publish, discord.ButtonStyle.success)
            self.button("Regenerate", self.regenerate, discord.ButtonStyle.danger)
            self.button("View Statistics", self.stats)
            self.button("Export Results", self.export)
        if s["status"] in ("loading", "resolving", "confirming", "running", "draft"):
            self.button("Cancel", self.cancel, discord.ButtonStyle.danger, row=3)
        self.edit = edit

    async def fresh(self, i):
        s = await self.service.checked(actor(i), self.s["id"])
        if s["version"] != self.s["version"]:
            raise UserError("These controls are outdated. Use /pods status for the latest session.")
        return s

    def add_names(self, names, callback, page, placeholder):
        self.names = names
        page = min(max(0, page), max(0, (len(names) - 1) // 25))
        self.page = page
        options = [
            discord.SelectOption(label=n[:100], value=str(index))
            for index, n in enumerate(names[page * 25 : page * 25 + 25], page * 25)
        ]
        if options:
            select = discord.ui.Select(placeholder=placeholder[:150], options=options, row=0)

            async def selected(i):
                try:
                    await i.response.defer(ephemeral=True, thinking=True)
                    await self.fresh(i)
                    await callback(i, names[int(select.values[0])])
                except Exception as exc:
                    await report_error(i, exc)

            select.callback = selected
            self.add_item(select)
        self.button("Previous page", self.previous, row=1, disabled=page == 0)
        self.button("Next page", self.next, row=1, disabled=(page + 1) * 25 >= len(names))

    async def page_to(self, i, page):
        await i.response.defer(ephemeral=True, thinking=True)
        s = await self.fresh(i)
        await show_session(i, self.service, s, page, self.query, self.edit)

    async def previous(self, i):
        await self.page_to(i, self.page - 1)

    async def next(self, i):
        await self.page_to(i, self.page + 1)

    async def edit_names(self, i):
        await i.response.defer(ephemeral=True, thinking=True)
        await show_session(i, self.service, await self.fresh(i), edit=True)

    async def reopen(self, i, incoming):
        s = await self.service.edit_resolution(actor(i), self.s["id"], self.s["version"], incoming)
        await show_session(i, self.service, s)

    async def search(self, i):
        async def submit(i, query):
            await show_session(i, self.service, await self.fresh(i), query=query)

        await i.response.send_modal(
            TextModal("Search historical players", "Part of a name", submit, max_length=80)
        )

    async def select_identity(self, i, target):
        incoming = next(p for p in self.s["data"]["roster"] if p not in self.s["data"]["resolved"])
        s = await self.service.resolve(actor(i), self.s["id"], self.s["version"], incoming, target)
        await show_session(i, self.service, s)

    async def mark_new(self, i):
        await i.response.defer(ephemeral=True, thinking=True)
        await self.fresh(i)
        await self.select_identity(i, None)

    async def generate(self, i):
        await i.response.defer(ephemeral=True, thinking=True)
        await self.fresh(i)
        await reply(
            i,
            content="Testing randomized assignments… Use /pods status for progress or /pods cancel to stop.",
        )
        s = await self.service.generate(actor(i), self.s["id"], self.s["version"])
        await show_session(i, self.service, s)

    async def regenerate(self, i):
        await i.response.defer(ephemeral=True, thinking=True)
        await self.fresh(i)
        view = Actions(self.service, self.s["owner"])
        view.button("Confirm Regeneration", self.generate, discord.ButtonStyle.danger)
        await reply(
            i,
            content=f"Draft {self.s['data']['attempt']} already exists. Regeneration is recorded permanently. Confirm to replace this draft.",
            view=view,
        )

    async def publish(self, i):
        await i.response.defer(ephemeral=True, thinking=True)
        await self.fresh(i)
        channel = i.client.get_channel(self.service.config.channel_id) or await i.client.fetch_channel(
            self.service.config.channel_id
        )
        if getattr(getattr(channel, "guild", None), "id", None) != self.s["guild"]:
            raise UserError("The configured announcement channel is not in this server.")

        async def send(s):
            message = await channel.send(
                **assignment_payload(s, self.service.config.display_historical),
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return message.id

        s = await self.service.publish(actor(i), self.s["id"], self.s["version"], send)
        await reply(
            i,
            content=f"Published: https://discord.com/channels/{s['guild']}/{channel.id}/{s['data']['publication_message_id']}",
        )

    async def stats(self, i):
        await i.response.defer(ephemeral=True, thinking=True)
        s = await self.fresh(i)
        attempts = await self.service.db(self.service.repo.attempts, s["id"])
        await reply(i, **stats_payload(s, attempts))

    async def export(self, i):
        import json

        await i.response.defer(ephemeral=True, thinking=True)
        s = await self.fresh(i)
        await reply(i, file=text_file("pod-session.json", json.dumps(s, ensure_ascii=False, indent=2)))

    async def cancel(self, i):
        await i.response.defer(ephemeral=True, thinking=True)
        s = await self.service.cancel(actor(i), self.s["id"], self.s["version"])
        await reply(i, content=status_text(s))


async def show_session(i, service, s, page=0, query="", edit=False):
    d = s["data"]
    view = SessionView(service, s, page, query, edit)
    if s["status"] == "draft":
        await reply(
            i,
            content=f"Draft {d['attempt']} — review before publishing.",
            view=view,
            **assignment_payload(s, service.config.display_historical, draft=True),
        )
        return
    content = status_text(s)
    if edit:
        content += "\nChoose a registration name to correct."
    elif s["status"] == "resolving":
        incoming = next(p for p in d["roster"] if p not in d["resolved"])
        content += f"\nAutomatically resolved: {d['auto_resolved']}\nCurrently reviewing: {safe(incoming)}\n{safe(d['reasons'][incoming])}\nSelect a historical identity or mark this player as new. Fuzzy suggestions require your selection."
    if hasattr(view, "names"):
        content += (
            f"\nPage {view.page + 1} / {max(1, (len(view.names) + 24) // 25)} • {len(view.names)} matches"
        )
        if not view.names:
            content += "\nNo matches. Search again with a shorter name."
    kwargs = {"content": content, "view": view}
    if s["status"] == "confirming":
        lines = [f"{p} -> {d['resolved'][p] or '(NEW — no history)'}" for p in d["roster"]]
        summary = "\n".join(lines)
        kwargs["content"] += "\nReview the attached roster before confirming generation."
        kwargs["file"] = text_file("roster-confirmation.txt", summary)
    await reply(i, **kwargs)
