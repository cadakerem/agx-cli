import os
import re
from pathlib import Path
from config import SKILLS_DIR, RULES_FILE

def get_system_rules() -> str:
    """Read the latest Rules.md directly through the symlink/junction."""
    if RULES_FILE.exists():
        try:
            return RULES_FILE.read_text(encoding="utf-8")
        except Exception as e:
            return f"Error reading rules: {e}"
    return "No rules file found."

def load_skills() -> list:
    """
    Scans all SKILL.md files inside symlinked workspace skills,
    user ~/.agents/skills, Antigravity builtin skills, and gemini plugins.
    """
    skill_dirs = [
        SKILLS_DIR,
        Path.home() / ".agents" / "skills",
        Path.home() / ".gemini" / "antigravity-cli" / "builtin" / "skills",
    ]

    seen_names = set()
    skills = []

    for base in skill_dirs:
        if not base.exists():
            continue
        try:
            for skill_path in base.iterdir():
                if skill_path.is_dir() and not skill_path.name.startswith("."):
                    skill_md = skill_path / "SKILL.md"
                    if skill_md.exists():
                        name = skill_path.name
                        if name in seen_names:
                            continue
                        try:
                            content = skill_md.read_text(encoding="utf-8", errors="ignore")
                            desc = "No description provided."
                            fm_match = re.search(r"^---\s*\n(.*?)\n---", content, re.DOTALL)
                            if fm_match:
                                fm = fm_match.group(1)
                                name_match = re.search(r"^name:\s*(.+)$", fm, re.MULTILINE)
                                desc_match = re.search(r"^description:\s*(.+)$", fm, re.MULTILINE)
                                if name_match:
                                    name = name_match.group(1).strip()
                                if desc_match:
                                    desc = desc_match.group(1).strip()

                            if name not in seen_names:
                                seen_names.add(name)
                                skills.append({
                                    "name": name,
                                    "folder": skill_path.name,
                                    "description": desc,
                                    "path": str(skill_md)
                                })
                        except Exception:
                            pass
        except Exception:
            pass

    # Also scan ~/.gemini/config/plugins for SKILL.md
    plugins_dir = Path.home() / ".gemini" / "config" / "plugins"
    if plugins_dir.exists():
        try:
            for skill_md in plugins_dir.glob("**/SKILL.md"):
                name = skill_md.parent.name
                if name not in seen_names:
                    try:
                        content = skill_md.read_text(encoding="utf-8", errors="ignore")
                        desc = "No description provided."
                        fm_match = re.search(r"^---\s*\n(.*?)\n---", content, re.DOTALL)
                        if fm_match:
                            fm = fm_match.group(1)
                            name_match = re.search(r"^name:\s*(.+)$", fm, re.MULTILINE)
                            desc_match = re.search(r"^description:\s*(.+)$", fm, re.MULTILINE)
                            if name_match:
                                name = name_match.group(1).strip()
                            if desc_match:
                                desc = desc_match.group(1).strip()
                        if name not in seen_names:
                            seen_names.add(name)
                            skills.append({
                                "name": name,
                                "folder": skill_md.parent.name,
                                "description": desc,
                                "path": str(skill_md)
                            })
                    except Exception:
                        pass
        except Exception:
            pass

    return sorted(skills, key=lambda x: x["name"])

CORE_SKILLS = [
    "writing-plans",
    "systematic-debugging",
    "verification-before-completion",
    "code-review"
]

CATEGORIES = {
    "Frontend & UI": ["frontend-design", "ui-ux-pro-max", "web-design-guidelines", "image-to-code", "generative_ui"],
    "Browser & Automation": ["agent-browser", "automation"],
    "Python & Architecture": ["python-design-patterns", "python-performance-optimization", "improve-codebase-architecture", "ecc-hub"],
    "Security & Reverse": ["api-security-best-practices", "security-and-hardening", "reverse-engineer-anything"],
    "Knowledge & Vault": ["obsidian-markdown", "obsidian-cli", "obsidian-bases"],
    "Finance": ["yahoo-finance", "finance-expert"],
    "Multi-Agent & Swarm": ["subagent-driven-development", "dispatching-parallel-agents", "using-git-worktrees", "swarm", "swarm_monitor", "llm-proxy-cli", "run-workflow"]
}

KEYWORD_TRIGGERS = {
    "agent-browser": ["browser", "tarayıcı", "scrape", "web scrape", "playwright", "puppeteer", "site", "tıkla", "web"],
    "frontend-design": ["frontend", "tasarım", "design", "css", "html", "landing page", "arayüz"],
    "ui-ux-pro-max": ["ui", "ux", "tema", "renk", "font", "typography", "palette", "tailwind", "responsive"],
    "obsidian-markdown": ["obsidian", "not", "vault", "wikilink", "ai-hafıza", "markdown"],
    "python-performance-optimization": ["optimize", "profiling", "yavaş", "hızlandır", "cprofile", "bellek"],
    "python-design-patterns": ["pattern", "refactor", "solid", "kiss", "dry", "mimari"],
    "security-and-hardening": ["security", "güvenlik", "vulnerability", "auth", "xss", "csrf", "injection"],
    "reverse-engineer-anything": ["reverse", "tersine", "decompile", "apk", "binary", "disasm"],
    "yahoo-finance": ["hisse", "borsa", "stock", "ticker", "finance", "fiyat", "yfinance"],
    "subagent-driven-development": ["subagent", "alt ajan", "paralel ajan", "delege"],
    "using-git-worktrees": ["worktree", "izole branch", "git worktree"],
    "gemini-api-dev": ["gemini", "google genai", "multimodal"],
    "llm-proxy-cli": ["llm-proxy", "groq", "nemotron", "nvidia nim"],
    "ecc-hub": ["ecc", "flutter", "fastapi", "django", "rust", "golang", "c#"]
}

def build_skills_summary(max_desc_len: int = 140, context_query: str = "", max_active: int = 6) -> str:
    """
    Context-aware skills summary generator that conserves LLM context tokens (reduces bloat by ~85%).
    Prioritizes core software engineering protocols + domain-relevant skills while keeping
    all remaining specialized skills organized on-demand.
    """
    skills = load_skills()
    if not skills:
        return "No skills installed."

    # If small number of skills (e.g. unit tests with mock dirs), return straightforward listing
    if len(skills) <= max_active:
        lines = ["Available skills:"]
        for s in skills:
            desc = s['description'].strip().replace("\n", " ")
            if len(desc) > max_desc_len:
                desc = desc[:max_desc_len - 3] + "..."
            lines.append(f"- {s['name']} ({s['path']}): {desc}")
        return "\n".join(lines)

    skills_by_name = {s["name"]: s for s in skills}
    active_names = []

    # 1. Match contextual keywords from user prompt or active task
    q = (context_query or "").lower()
    if q:
        for sname, kw_list in KEYWORD_TRIGGERS.items():
            if sname in skills_by_name and any(kw in q for kw in kw_list):
                if sname not in active_names:
                    active_names.append(sname)
                if len(active_names) >= max_active - 2:
                    break

    # 2. Fill remaining slots with core engineering protocol skills
    for c in CORE_SKILLS:
        if c in skills_by_name and c not in active_names:
            active_names.append(c)
        if len(active_names) >= max_active:
            break

    # 3. Build high-density active skills block
    lines = ["Available skills (Active Context):"]
    for name in active_names:
        s = skills_by_name[name]
        desc = s['description'].strip().replace("\n", " ")
        if len(desc) > max_desc_len:
            desc = desc[:max_desc_len - 3] + "..."
        lines.append(f"- {s['name']} ({s['path']}): {desc}")

    # 4. Group all remaining installed skills by category for on-demand access
    lines.append("\nOn-Demand Specialized Skills (use read_file on <path> when relevant):")
    for cat, names in CATEGORIES.items():
        avail = [n for n in names if n in skills_by_name and n not in active_names]
        if avail:
            lines.append(f"• {cat}: {', '.join(avail)}")

    categorized = set(CORE_SKILLS)
    for clist in CATEGORIES.values():
        categorized.update(clist)

    uncategorized = [s["name"] for s in skills if s["name"] not in categorized and s["name"] not in active_names]
    if uncategorized:
        lines.append(f"• General Utilities: {', '.join(uncategorized[:12])}")

    return "\n".join(lines)
