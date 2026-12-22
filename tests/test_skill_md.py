"""SKILL.md frontmatter must load in strict YAML parsers (Codex, npx skills, Claude.ai, ChatGPT), not only Claude Code."""
import os
import re
import unittest

SKILL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "printable-topo-map", "SKILL.md")


class Frontmatter(unittest.TestCase):
    def test_name_and_description_follow_the_agent_skills_spec(self):
        with open(SKILL, encoding="utf-8") as f:
            front = f.read().split("---")[1]
        self.assertRegex(front, r"(?m)^name: printable-topo-map$")
        desc = re.search(r"(?m)^description: (.*)$", front).group(1)
        if desc[0] in "'\"":  # quoted scalar: strip the quotes
            self.assertEqual(desc[-1], desc[0])
            desc = desc[1:-1]
        else:  # plain scalar: these break strict YAML parsers
            self.assertNotIn(": ", desc)
            self.assertNotIn(" #", desc)
        self.assertLessEqual(len(desc), 1024)
        self.assertNotRegex(desc, "[<>]")  # OpenAI's skill validator rejects angle brackets


ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SKILL_DIR = os.path.dirname(SKILL)


class Package(unittest.TestCase):
    def test_skill_md_body(self):
        with open(SKILL, encoding="utf-8") as f:
            text = f.read()
        self.assertNotRegex(text, "[<>]")
        front = text.split("---")[1]
        self.assertRegex(front, r"(?m)^license: MIT$")
        self.assertRegex(front, r"(?m)^  author: Lorch Labs LLC$")
        self.assertRegex(front, r'(?m)^  version: "1.0.2"$')
        for ref in re.findall(r"`((?:references|scripts)/[\w.-]+)`", text):
            self.assertTrue(os.path.isfile(os.path.join(SKILL_DIR, ref)), ref)

    def test_scripts_have_help(self):
        import subprocess
        import sys
        for script in ("topo_map.py", "geo.py"):
            r = subprocess.run([sys.executable, os.path.join(SKILL_DIR, "scripts", script), "--help"],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("usage", r.stdout)

    def test_readme_license_and_manifests(self):
        import json
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            readme = f.read()
        self.assertTrue(readme.rstrip("\n").endswith(
            "<sub>Made by Lorch Labs LLC \u00b7 [lorchlabs.com](https://lorchlabs.com) \u00b7 "
            "[admin@lorchlabs.com](mailto:admin@lorchlabs.com)</sub>"))
        self.assertIn("/plugin marketplace add LorchZachery/printable-topo-map", readme)
        self.assertIn("/plugin install printable-topo-map@printable-topo-map", readme)
        self.assertIn("npx skills add LorchZachery/printable-topo-map", readme)
        with open(os.path.join(ROOT, "LICENSE"), encoding="utf-8") as f:
            self.assertIn("Copyright (c) 2026 Lorch Labs LLC", f.read())
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            plugin = json.load(f)
        with open(os.path.join(ROOT, ".claude-plugin", "marketplace.json"), encoding="utf-8") as f:
            market = json.load(f)
        self.assertEqual(plugin["name"], "printable-topo-map")
        self.assertEqual(plugin["version"], "1.0.2")
        self.assertEqual(plugin["repository"], "https://github.com/LorchZachery/printable-topo-map")
        self.assertEqual(market["plugins"][0]["name"], "printable-topo-map")


if __name__ == "__main__":
    unittest.main()
