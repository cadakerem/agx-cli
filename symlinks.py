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
    """Scans all SKILL.md files inside the symlinked skills directory."""
    skills = []
    if not SKILLS_DIR.exists():
        return skills

    for skill_path in SKILLS_DIR.iterdir():
        if skill_path.is_dir():
            skill_md = skill_path / "SKILL.md"
            if skill_md.exists():
                try:
                    content = skill_md.read_text(encoding="utf-8")
                    # Parse YAML frontmatter
                    name = skill_path.name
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
                    
                    skills.append({
                        "name": name,
                        "folder": skill_path.name,
                        "description": desc,
                        "path": str(skill_md)
                    })
                except Exception:
                    pass
    return sorted(skills, key=lambda x: x["name"])

def build_skills_summary() -> str:
    """Formats skills list for system prompt injection."""
    skills = load_skills()
    if not skills:
        return "No skills installed."
    
    lines = ["Available skills:"]
    for s in skills:
        lines.append(f"- {s['name']} ({s['path']}): {s['description']}")
    return "\n".join(lines)
