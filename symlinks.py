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

def build_skills_summary(max_desc_len: int = 140) -> str:
    """Formats skills list for system prompt injection in high-density compact form to conserve token quotas."""
    skills = load_skills()
    if not skills:
        return "No skills installed."
    
    lines = ["Available skills:"]
    for s in skills:
        desc = s['description'].strip().replace("\n", " ")
        if len(desc) > max_desc_len:
            desc = desc[:max_desc_len - 3] + "..."
        lines.append(f"- {s['name']} ({s['path']}): {desc}")
    return "\n".join(lines)
