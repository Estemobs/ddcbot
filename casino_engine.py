"""Casino game engine: catalogue, draws, inventory, quests, stats.

No dependency on discord.py, on purpose: everything about chance and rules is
here and can be tested on its own, and the cog only keeps the display and the
role assignment. The web dashboard imports the same module to compute the RTP
without duplicating the formulas.

Nothing is hard-coded: a game is a row of `casino_games` plus its prizes.
Three ways to draw, which cover boxes, slot machines, lotto and dice:

- ``weighted``   weighted draw among the prizes (boxes, slot machines)
- ``dice_sum``   sum of N dice, the prize depends on the sum (gold lotto)
- ``dice_guess`` the player bets on a value and wins if the die lands on it

The games, quests and items with ``guild_id = 0`` come from the old system,
which was global: they stay visible from every server, and a game of the
server with the same slug hides them.
"""

import json
import random
import time

from embed_utils import NAME_LIMIT

# Kinds of reward a prize or a quest can give.
REWARD_KINDS = ("money", "role", "ticket", "item", "nothing")
GAME_KINDS = ("weighted", "dice_sum", "dice_guess")

# Access conditions of a game. One is enough; the player uses the cheapest
# of those they meet.
#   free   : open to everyone
#   role   : own a role, uses nothing up
#   ticket : use up a ticket in the name of the game
#   price  : pay the price of the game
ACCESS_KINDS = ("free", "role", "ticket", "price")

# Resolution order: from the cheapest to the most expensive for the player.
ACCESS_PRIORITY = ("free", "role", "ticket", "price")

LEGACY_GUILD = 0


class CasinoError(Exception):
    """Game rule error, meant to be shown to the player."""


class Reward:
    """Drawn reward, before it is applied (the cog assigns the role)."""

    __slots__ = ("kind", "value", "label")

    def __init__(self, kind: str, value: str, label: str = ""):
        self.kind = kind
        self.value = value
        self.label = label

    @property
    def money(self) -> float:
        """Amount in coins, 0 if the reward is not money."""
        if self.kind != "money":
            return 0.0
        try:
            return float(self.value)
        except (TypeError, ValueError):
            return 0.0

    def describe(self) -> str:
        if self.label:
            return self.label
        if self.kind == "money":
            return f"{self.money:,.0f} pieces".replace(",", " ")
        if self.kind == "role":
            return f"role {self.value}"
        if self.kind == "ticket":
            return f"ticket {self.value}"
        if self.kind == "item":
            return str(self.value)
        return "nothing"

    def __repr__(self):
        return f"Reward({self.kind!r}, {self.value!r})"


class Outcome:
    """Full result of a play."""

    __slots__ = ("reward", "detail", "roll")

    def __init__(self, reward: Reward, detail: str = "", roll=None):
        self.reward = reward
        self.detail = detail
        self.roll = roll


class CasinoEngine:
    def __init__(self, db, rng=None):
        self.db = db
        self.rng = rng or random

    # ── Catalogue ────────────────────────────────────────────────────────────

    def list_games(self, guild_id: int, include_disabled: bool = False) -> list:
        """Games of the server, plus the inherited games not hidden by a local slug."""
        sql = (
            "SELECT * FROM casino_games WHERE guild_id IN (?, ?) "
            + ("" if include_disabled else "AND enabled = 1 ")
            + "ORDER BY guild_id DESC, price, slug"
        )
        rows = self.db.fetchall(sql, (guild_id, LEGACY_GUILD))
        seen = set()
        games = []
        for row in rows:
            game = dict(row)
            if game["slug"] in seen:
                continue  # a game of the server hides the inherited one with the same slug
            seen.add(game["slug"])
            game["config"] = _load_json(game["config_json"])
            game["access"] = parse_access(game)
            games.append(game)
        return games

    def get_game(self, guild_id: int, slug: str):
        row = self.db.fetchone(
            "SELECT * FROM casino_games WHERE guild_id IN (?, ?) AND slug = ? "
            "ORDER BY guild_id DESC LIMIT 1",
            (guild_id, LEGACY_GUILD, slug),
        )
        if row is None:
            return None
        game = dict(row)
        game["config"] = _load_json(game["config_json"])
        game["access"] = parse_access(game)
        return game

    def create_game(self, guild_id: int, slug: str, display_name: str = "",
                    kind: str = "weighted", category: str = "", price: float = 0,
                    cooldown_seconds: int = 0, description: str = "",
                    config: dict = None, access: list = None) -> int:
        if kind not in GAME_KINDS:
            raise CasinoError(f"Unknown game type: {kind}")
        slug = normalize_slug(slug)
        if not slug:
            raise CasinoError("The game name cannot be empty.")
        self.db.execute(
            "INSERT INTO casino_games (guild_id, slug, display_name, kind, category, "
            "price, cooldown_seconds, description, config_json, access_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id, slug) DO UPDATE SET "
            "display_name=excluded.display_name, kind=excluded.kind, "
            "category=excluded.category, price=excluded.price, "
            "cooldown_seconds=excluded.cooldown_seconds, "
            "description=excluded.description, config_json=excluded.config_json, "
            "access_json=excluded.access_json",
            (guild_id, slug, (display_name or slug)[:NAME_LIMIT], kind, category[:NAME_LIMIT], price,
             cooldown_seconds, description, json.dumps(config or {}),
             json.dumps(normalize_access(access))),
        )
        # Not lastrowid: it is another row's id when a game was updated
        return self.get_game(guild_id, slug)["id"]

    def update_game(self, game_id: int, **fields):
        if "config" in fields:
            fields["config_json"] = json.dumps(fields.pop("config"))
        if not fields:
            return
        if "access" in fields:
            fields["access_json"] = json.dumps(normalize_access(fields.pop("access")))
        allowed = {"display_name", "kind", "category", "price", "cooldown_seconds",
                   "enabled", "description", "config_json", "slug", "access_json"}
        unknown = set(fields) - allowed
        if unknown:
            raise CasinoError(f"Unknown fields: {sorted(unknown)}")
        for key in ("display_name", "category"):
            if key in fields:
                fields[key] = (fields[key] or "")[:NAME_LIMIT]
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(
            f"UPDATE casino_games SET {sets} WHERE id = ?",
            list(fields.values()) + [game_id],
        )

    def delete_game(self, game_id: int):
        self.db.execute("DELETE FROM casino_lots WHERE game_id = ?", (game_id,))
        self.db.execute("DELETE FROM casino_games WHERE id = ?", (game_id,))

    # ── Prizes ─────────────────────────────────────────────────────────────────

    def list_lots(self, game_id: int) -> list:
        return [dict(r) for r in self.db.fetchall(
            "SELECT * FROM casino_lots WHERE game_id = ? ORDER BY position, id", (game_id,)
        )]

    def add_lot(self, game_id: int, reward_kind: str, reward_value, label: str = "",
                weight: float = 1, outcome=None, position=None) -> int:
        if reward_kind not in REWARD_KINDS:
            raise CasinoError(f"Unknown prize type: {reward_kind}")
        if weight < 0:
            raise CasinoError("A weight cannot be negative.")
        if position is None:
            row = self.db.fetchone(
                "SELECT COALESCE(MAX(position), -1) + 1 AS p FROM casino_lots WHERE game_id = ?",
                (game_id,),
            )
            position = row["p"]
        cur = self.db.execute(
            "INSERT INTO casino_lots (game_id, position, reward_kind, reward_value, "
            "label, weight, outcome) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (game_id, position, reward_kind, str(reward_value), label, weight, outcome),
        )
        return cur.lastrowid

    def update_lot(self, lot_id: int, **fields):
        allowed = {"reward_kind", "reward_value", "label", "weight", "outcome", "position"}
        unknown = set(fields) - allowed
        if unknown:
            raise CasinoError(f"Unknown fields: {sorted(unknown)}")
        if not fields:
            return
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(
            f"UPDATE casino_lots SET {sets} WHERE id = ?", list(fields.values()) + [lot_id]
        )

    def delete_lot(self, lot_id: int):
        self.db.execute("DELETE FROM casino_lots WHERE id = ?", (lot_id,))

    # ── Acces ────────────────────────────────────────────────────────────────

    @staticmethod
    def resolve_access(game: dict, *, has_ticket: bool = False, role_ids=None,
                       balance: float = 0.0):
        """Condition the player can use, or None if they meet none.

        The conditions are checked from the cheapest to the most expensive:
        no need to burn a ticket when a role already gives access.
        """
        options = game.get("access") or parse_access(game)
        role_ids = set(role_ids or [])
        price = float(game.get("price") or 0)

        by_kind = {}
        for option in options:
            by_kind.setdefault(option["kind"], []).append(option)

        for kind in ACCESS_PRIORITY:
            for option in by_kind.get(kind, []):
                if kind == "free":
                    return option
                if kind == "role":
                    try:
                        if int(option.get("value") or 0) in role_ids:
                            return option
                    except (TypeError, ValueError):
                        continue
                elif kind == "ticket" and has_ticket:
                    return option
                elif kind == "price" and balance >= price:
                    return option
        return None

    @staticmethod
    def access_kinds(game: dict) -> set:
        return {option["kind"] for option in (game.get("access") or parse_access(game))}

    # ── Cooldowns and counters ───────────────────────────────────────────────

    def last_play_at(self, guild_id: int, user_id: int, slug: str) -> float:
        row = self.db.fetchone(
            "SELECT MAX(played_at) AS t FROM casino_plays "
            "WHERE guild_id = ? AND user_id = ? AND game_slug = ?",
            (guild_id, user_id, slug),
        )
        return row["t"] or 0.0

    def cooldown_remaining(self, guild_id: int, user_id: int, game: dict, now=None) -> float:
        """Seconds left before the player can play again (0 if ready)."""
        cooldown = game.get("cooldown_seconds") or 0
        if cooldown <= 0:
            return 0.0
        now = time.time() if now is None else now
        elapsed = now - self.last_play_at(guild_id, user_id, game["slug"])
        return max(0.0, cooldown - elapsed)

    def play_count(self, guild_id: int, user_id: int, slug: str = None,
                   category: str = None) -> int:
        """Number of plays of a player, can be filtered by game or category."""
        sql = "SELECT COUNT(*) AS c FROM casino_plays WHERE guild_id = ? AND user_id = ?"
        params = [guild_id, user_id]
        if slug:
            sql += " AND game_slug = ?"
            params.append(slug)
        if category:
            sql += " AND category = ?"
            params.append(category)
        return self.db.fetchone(sql, params)["c"]

    def play_counts_by_game(self, guild_id: int, user_id: int) -> dict:
        rows = self.db.fetchall(
            "SELECT game_slug, COUNT(*) AS c FROM casino_plays "
            "WHERE guild_id = ? AND user_id = ? GROUP BY game_slug ORDER BY c DESC",
            (guild_id, user_id),
        )
        return {r["game_slug"]: r["c"] for r in rows}

    def record_play(self, guild_id: int, user_id: int, game: dict,
                    cost: float, payout: float, detail: str = ""):
        self.db.execute(
            "INSERT INTO casino_plays (guild_id, user_id, game_slug, category, "
            "cost, payout, detail) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (guild_id, user_id, game["slug"], game.get("category") or "",
             cost, payout, detail),
        )

    # ── Draws ──────────────────────────────────────────────────────────────

    def draw(self, game: dict, guess=None) -> Outcome:
        """Play one round and return the result, without touching the balance."""
        kind = game.get("kind") or "weighted"
        if kind == "weighted":
            return self._draw_weighted(game)
        if kind == "dice_sum":
            return self._draw_dice_sum(game)
        if kind == "dice_guess":
            return self._draw_dice_guess(game, guess)
        raise CasinoError(f"Unknown game type: {kind}")

    def _draw_weighted(self, game: dict) -> Outcome:
        lots = [lot for lot in self.list_lots(game["id"]) if lot["weight"] > 0]
        if not lots:
            raise CasinoError("This game has no prize configured.")
        weights = [lot["weight"] for lot in lots]
        lot = self.rng.choices(lots, weights=weights, k=1)[0]
        return Outcome(_lot_reward(lot), detail=lot["label"] or "")

    def _draw_dice_sum(self, game: dict) -> Outcome:
        config = game.get("config") or {}
        dice = int(config.get("dice", 2))
        faces = int(config.get("faces", 6))
        if dice < 1 or faces < 2:
            raise CasinoError("Invalid dice configuration.")
        rolls = [self.rng.randint(1, faces) for _ in range(dice)]
        total = sum(rolls)
        lots = {lot["outcome"]: lot for lot in self.list_lots(game["id"])}
        lot = lots.get(total)
        detail = " + ".join(str(r) for r in rolls) + f" = {total}"
        if lot is None:
            return Outcome(Reward("nothing", "0"), detail=detail, roll=rolls)
        return Outcome(_lot_reward(lot), detail=detail, roll=rolls)

    def _draw_dice_guess(self, game: dict, guess) -> Outcome:
        config = game.get("config") or {}
        faces = int(config.get("faces", 6))
        win = float(config.get("win_amount", 0))
        lose = float(config.get("lose_amount", 0))
        if guess is None:
            raise CasinoError(f"Choose a number between 1 and {faces}.")
        try:
            guess = int(guess)
        except (TypeError, ValueError):
            raise CasinoError(f"Choose a number between 1 and {faces}.") from None
        if not 1 <= guess <= faces:
            raise CasinoError(f"Choose a number between 1 and {faces}.")
        roll = self.rng.randint(1, faces)
        if roll == guess:
            return Outcome(Reward("money", str(win)), detail=f"die: {roll} (won)", roll=roll)
        return Outcome(Reward("money", str(-lose)), detail=f"die: {roll} (lost)", roll=roll)

    # ── Inventory ───────────────────────────────────────────────────────────

    def add_item(self, guild_id: int, user_id: int, item_name: str,
                 item_kind: str = "ticket"):
        self.db.execute(
            "INSERT INTO casino_inventory (guild_id, user_id, item_kind, item_name) "
            "VALUES (?, ?, ?, ?)",
            (guild_id, user_id, item_kind, item_name),
        )

    def has_ticket(self, guild_id: int, user_id: int, slug: str) -> bool:
        return self.db.fetchone(
            "SELECT 1 FROM casino_inventory WHERE guild_id IN (?, ?) AND user_id = ? "
            "AND item_kind = 'ticket' AND item_name = ? LIMIT 1",
            (guild_id, LEGACY_GUILD, user_id, slug),
        ) is not None

    def take_ticket(self, guild_id: int, user_id: int, slug: str) -> bool:
        """Use up one opening ticket. The inherited tickets go last."""
        row = self.db.fetchone(
            "SELECT id FROM casino_inventory WHERE guild_id IN (?, ?) AND user_id = ? "
            "AND item_kind = 'ticket' AND item_name = ? ORDER BY guild_id DESC LIMIT 1",
            (guild_id, LEGACY_GUILD, user_id, slug),
        )
        if row is None:
            return False
        self.db.execute("DELETE FROM casino_inventory WHERE id = ?", (row["id"],))
        return True

    def inventory(self, guild_id: int, user_id: int) -> dict:
        rows = self.db.fetchall(
            "SELECT item_kind, item_name, COUNT(*) AS c FROM casino_inventory "
            "WHERE guild_id IN (?, ?) AND user_id = ? GROUP BY item_kind, item_name "
            "ORDER BY item_kind, item_name",
            (guild_id, LEGACY_GUILD, user_id),
        )
        return {(r["item_kind"], r["item_name"]): r["c"] for r in rows}

    def clear_inventory(self, guild_id: int, user_id: int) -> int:
        cur = self.db.execute(
            "DELETE FROM casino_inventory WHERE guild_id IN (?, ?) AND user_id = ?",
            (guild_id, LEGACY_GUILD, user_id),
        )
        return cur.rowcount

    # ── Quests and tiers ────────────────────────────────────────────────────

    def list_quests(self, guild_id: int, include_disabled: bool = False) -> list:
        sql = (
            "SELECT * FROM casino_quests WHERE guild_id IN (?, ?) "
            + ("" if include_disabled else "AND enabled = 1 ")
            + "ORDER BY guild_id DESC, goal"
        )
        return [dict(r) for r in self.db.fetchall(sql, (guild_id, LEGACY_GUILD))]

    def create_quest(self, guild_id: int, name: str, goal: int, reward_kind: str,
                     reward_value, target_kind: str = "any", target_value: str = "",
                     description: str = "", repeatable: bool = False) -> int:
        if reward_kind not in REWARD_KINDS:
            raise CasinoError(f"Unknown reward type: {reward_kind}")
        if target_kind not in ("any", "game", "category", "role"):
            raise CasinoError(f"Unknown quest target: {target_kind}")
        if goal < 1:
            raise CasinoError("The goal must be at least 1.")
        name = name[:NAME_LIMIT]
        self.db.execute(
            "INSERT INTO casino_quests (guild_id, name, description, target_kind, "
            "target_value, goal, reward_kind, reward_value, repeatable) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id, name) DO UPDATE SET description=excluded.description, "
            "target_kind=excluded.target_kind, target_value=excluded.target_value, "
            "goal=excluded.goal, reward_kind=excluded.reward_kind, "
            "reward_value=excluded.reward_value, repeatable=excluded.repeatable",
            (guild_id, name, description, target_kind, target_value, goal,
             reward_kind, str(reward_value), int(repeatable)),
        )
        # lastrowid is another row's id when the conflict clause updated a row
        return self.db.fetchone(
            "SELECT id FROM casino_quests WHERE guild_id = ? AND name = ?", (guild_id, name)
        )["id"]

    def delete_quest(self, quest_id: int):
        self.db.execute("DELETE FROM casino_quest_claims WHERE quest_id = ?", (quest_id,))
        self.db.execute("DELETE FROM casino_quests WHERE id = ?", (quest_id,))

    def quest_progress(self, guild_id: int, user_id: int, quest: dict,
                       role_ids=None) -> int:
        """Progress of the player on a quest, counted PER PLAYER."""
        target = quest["target_kind"]
        if target == "game":
            return self.play_count(guild_id, user_id, slug=quest["target_value"])
        if target == "category":
            return self.play_count(guild_id, user_id, category=quest["target_value"])
        if target == "role":
            if role_ids is None:
                return 0
            try:
                wanted = int(quest["target_value"])
            except (TypeError, ValueError):
                return 0
            return 1 if wanted in set(role_ids) else 0
        return self.play_count(guild_id, user_id)

    def claimed_count(self, quest_id: int, user_id: int) -> int:
        row = self.db.fetchone(
            "SELECT claimed_count FROM casino_quest_claims WHERE quest_id = ? AND user_id = ?",
            (quest_id, user_id),
        )
        return row["claimed_count"] if row else 0

    def claimable_quests(self, guild_id: int, user_id: int, role_ids=None) -> list:
        """Quests whose reward is due to the player and not paid yet."""
        due = []
        for quest in self.list_quests(guild_id):
            progress = self.quest_progress(guild_id, user_id, quest, role_ids)
            already = self.claimed_count(quest["id"], user_id)
            if quest["repeatable"]:
                earned = progress // quest["goal"]
            else:
                earned = 1 if progress >= quest["goal"] else 0
            if earned > already:
                due.append((quest, earned - already, progress))
        return due

    def mark_claimed(self, quest_id: int, user_id: int, count: int):
        self.db.execute(
            "INSERT INTO casino_quest_claims (quest_id, user_id, claimed_count, last_claim_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(quest_id, user_id) DO UPDATE SET "
            "claimed_count = claimed_count + excluded.claimed_count, "
            "last_claim_at = excluded.last_claim_at",
            (quest_id, user_id, count, time.time()),
        )

    # ── Presentation and effects ───────────────────────────────────────────────

    def get_style(self, guild_id: int) -> dict:
        """Display/animation settings of the server, defaults if never configured."""
        self.db.execute(
            "INSERT OR IGNORE INTO casino_config (guild_id) VALUES (?)", (guild_id,)
        )
        row = self.db.fetchone("SELECT * FROM casino_config WHERE guild_id = ?", (guild_id,))
        style = dict(row)
        style["reels"] = [s for s in (style["reel_symbols"] or "").split(",") if s.strip()]
        return style

    def update_style(self, guild_id: int, **fields):
        self.get_style(guild_id)
        allowed = {
            "animations_enabled", "frame_count", "frame_delay_ms", "reel_symbols",
            "reel_width", "suspense_text", "win_emoji", "lose_emoji", "win_color",
            "lose_color", "jackpot_threshold", "jackpot_text", "announce_channel_id",
            "currency_symbol",
        }
        unknown = set(fields) - allowed
        if unknown:
            raise CasinoError(f"Unknown fields: {sorted(unknown)}")
        if not fields:
            return
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(
            f"UPDATE casino_config SET {sets} WHERE guild_id = ?",
            list(fields.values()) + [guild_id],
        )

    def animation_frames(self, style: dict, final: str = None) -> list:
        """Successive frames of the spin, the last one being the result.

        The cog edits a single message with these frames: this gives the effect of
        spinning reels without spamming the channel.
        """
        reels = style.get("reels") or ["🎰"]
        width = max(1, int(style.get("reel_width") or 3))
        count = max(0, int(style.get("frame_count") or 0))
        frames = []
        for _ in range(count):
            frames.append(" ".join(self.rng.choice(reels) for _ in range(width)))
        if final is not None:
            frames.append(final)
        return frames

    def is_jackpot(self, style: dict, amount: float) -> bool:
        threshold = style.get("jackpot_threshold") or 0
        return threshold > 0 and amount >= threshold

    # ── Statistics ─────────────────────────────────────────────────────────

    def expected_value(self, game: dict) -> float:
        """Theoretical average win of a play, in coins.

        Lets the game master see if a game is profitable for the house: an average
        win above the price means that the game creates money.
        """
        kind = game.get("kind") or "weighted"
        if kind == "dice_guess":
            config = game.get("config") or {}
            faces = max(2, int(config.get("faces", 6)))
            win = float(config.get("win_amount", 0))
            lose = float(config.get("lose_amount", 0))
            return win / faces - lose * (faces - 1) / faces

        lots = self.list_lots(game["id"])
        if not lots:
            return 0.0

        if kind == "dice_sum":
            config = game.get("config") or {}
            dice = int(config.get("dice", 2))
            faces = int(config.get("faces", 6))
            distribution = dice_sum_distribution(dice, faces)
            by_outcome = {lot["outcome"]: lot for lot in lots}
            total = 0.0
            for outcome, probability in distribution.items():
                lot = by_outcome.get(outcome)
                if lot is not None:
                    total += probability * _lot_reward(lot).money
            return total

        weights = sum(lot["weight"] for lot in lots)
        if weights <= 0:
            return 0.0
        return sum(lot["weight"] * _lot_reward(lot).money for lot in lots) / weights

    def theoretical_rtp(self, game: dict):
        """Share of the bet that goes back to the player on average. None if the game is free."""
        price = game.get("price") or 0
        if price <= 0:
            return None
        return self.expected_value(game) / price

    def actual_stats(self, guild_id: int, slug: str = None) -> dict:
        """What the casino really took in and paid out."""
        sql = ("SELECT COUNT(*) AS plays, COALESCE(SUM(cost), 0) AS cost, "
               "COALESCE(SUM(payout), 0) AS payout FROM casino_plays WHERE guild_id = ?")
        params = [guild_id]
        if slug:
            sql += " AND game_slug = ?"
            params.append(slug)
        row = self.db.fetchone(sql, params)
        cost = row["cost"] or 0.0
        payout = row["payout"] or 0.0
        return {
            "plays": row["plays"],
            "cost": cost,
            "payout": payout,
            "net": cost - payout,
            "rtp": (payout / cost) if cost else None,
        }


# ── Helpers ──────────────────────────────────────────────────────────────

def _load_json(raw):
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


def _lot_reward(lot: dict) -> Reward:
    return Reward(lot["reward_kind"], lot["reward_value"], lot.get("label") or "")


def normalize_access(raw) -> list:
    """Normalised access conditions. Ignores what is invalid."""
    if raw is None:
        return []
    if isinstance(raw, list):
        candidate = raw
    else:
        try:
            candidate = json.loads(raw or "[]")
        except (TypeError, ValueError):
            return []
    if not isinstance(candidate, list):
        return []
    options, seen = [], set()
    for entry in candidate:
        if isinstance(entry, str):
            entry = {"kind": entry}
        if not isinstance(entry, dict):
            continue
        kind = str(entry.get("kind") or "").strip().lower()
        if kind not in ACCESS_KINDS:
            continue
        value = str(entry.get("value") or "").strip()
        if kind == "role":
            if not value.isdigit():
                continue  # a role without an id opens nothing
        else:
            value = ""
        key = (kind, value)
        if key in seen:
            continue
        seen.add(key)
        options.append({"kind": kind, "value": value})
    return options


def parse_access(game: dict) -> list:
    """Conditions of a game, with the historical fallback if nothing is defined.

    Without an explicit condition, a game stays paid if it has a price and free
    otherwise: games created before the conditions existed do not change
    behaviour.
    """
    options = normalize_access(game.get("access_json"))
    if options:
        return options
    return [{"kind": "price", "value": ""}] if (game.get("price") or 0) > 0 \
        else [{"kind": "free", "value": ""}]


def describe_access(game: dict, role_names: dict = None, currency: str = "") -> str:
    """Readable sentence that describes how to access the game."""
    role_names = role_names or {}
    price = float(game.get("price") or 0)
    parts = []
    for option in (game.get("access") or parse_access(game)):
        kind = option["kind"]
        if kind == "free":
            parts.append("free")
        elif kind == "ticket":
            parts.append("🎟️ ticket")
        elif kind == "price":
            parts.append(f"{price:,.0f}{currency}".replace(",", " ") if price else "free")
        elif kind == "role":
            parts.append("🛡️ " + (role_names.get(int(option["value"]), f"role {option['value']}")))
    return " or ".join(parts) if parts else "free"


def normalize_slug(name: str) -> str:
    """Slug usable in a command: lowercase, spaces turned into dashes.

    The old system required `isalpha()`, which forbade digits, spaces and
    dashes, so "Wood box" or "machine-season-1" were rejected.
    """
    slug = (name or "").strip().lower().replace(" ", "-").replace("_", "-")
    slug = "".join(c for c in slug if c.isalnum() or c == "-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug.strip("-")[:NAME_LIMIT].rstrip("-")


def dice_sum_distribution(dice: int, faces: int) -> dict:
    """Probability of each sum for `dice` dice with `faces` faces.

    The sum of several dice is not uniform: this is what balances a lotto-like
    prize table without having to set weights by hand.
    """
    distribution = {0: 1.0}
    for _ in range(max(1, dice)):
        rolled = {}
        for total, probability in distribution.items():
            for face in range(1, faces + 1):
                rolled[total + face] = rolled.get(total + face, 0.0) + probability / faces
        distribution = rolled
    return distribution


def format_duration(seconds: float) -> str:
    """Readable duration, for the cooldown messages."""
    seconds = int(max(0, seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}min" + (f" {seconds}s" if seconds else "")
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h" + (f" {minutes}min" if minutes else "")
    days, hours = divmod(hours, 24)
    return f"{days}d" + (f" {hours}h" if hours else "")
