"""Tests for language resolution used to pick the Semgrep file suffix and agent prompt.

Run from the backend directory:
    uv run --with pytest pytest
"""

import pytest

from context import detect_language_from_code, resolve_language_and_suffix


@pytest.mark.parametrize(
    "code, expected",
    [
        # Python
        ("import os\n\ndef main():\n    print(os.getcwd())\n", "python"),
        ("from flask import Flask\napp = Flask(__name__)\n", "python"),
        ("x = 1\n", "python"),  # nothing recognisable: default stays Python
        ("@dataclass\nclass A:\n    name: str\n    age: int\n", "python"),
        ("if x:\n    y()\nelse:\n    z()\n", "python"),
        # C#
        ("using System;\nnamespace App { public class A {} }\n", "csharp"),
        # JavaScript
        ("console.log(1)", "javascript"),
        ("const express = require('express');\nconst app = express();\n", "javascript"),
        ("import React from 'react';\nexport default function App() { return null; }\n", "javascript"),
        ("function add(a, b) {\n  return a + b;\n}\n", "javascript"),
        # TypeScript
        ("interface User {\n  name: string;\n}\nconst u: User = { name: 'a' };\n", "typescript"),
        ("export function greet(name: string): string {\n  return `hi ${name}`;\n}\n", "typescript"),
        ("@Injectable()\nexport class Api {\n  constructor(private http: HttpClient) {}\n}\n", "typescript"),
        # Go
        ("package main\n\nfunc main() {}\n", "go"),
        # Java
        ("public class Main {\n  public static void main(String[] args) {}\n}\n", "java"),
        # Kotlin
        ("fun main() {\n    val name = \"x\"\n    println(name)\n}\n", "kotlin"),
        # Swift
        ("import Foundation\nlet url = URL(string: \"https://x\")\n", "swift"),
        # Rust
        ("use std::fs;\nfn main() {\n    let mut x = 1;\n}\n", "rust"),
        # C / C++
        ("#include <stdio.h>\nint main() { char buf[10]; gets(buf); }\n", "c"),
        ("#include <iostream>\nint main() { std::cout << 1; }\n", "cpp"),
        # PHP
        ("<?php echo $_GET['x']; ?>", "php"),
        # Ruby
        ("require 'sinatra'\n\nget '/' do\n  puts params[:x]\nend\n", "ruby"),
        ("def hello\n  puts 'hi'\nend\n", "ruby"),
        # Terraform
        ('resource "aws_s3_bucket" "b" {\n  bucket = "x"\n}\n', "terraform"),
        # SQL
        ("SELECT * FROM users WHERE id = 1;", "sql"),
        # JSON
        ('{"name": "app", "version": "1.0.0"}', "json"),
        # YAML
        ("apiVersion: v1\nkind: Pod\nmetadata:\n  name: web\n", "yaml"),
    ],
)
def test_detect_language_from_code(code, expected):
    assert detect_language_from_code(code) == expected


@pytest.mark.parametrize(
    "language, expected",
    [
        ("ts", "typescript"),
        ("js", "javascript"),
        ("py", "python"),
        ("c#", "csharp"),
        ("cs", "csharp"),
        ("golang", "go"),
        ("c++", "cpp"),
        ("TypeScript", "typescript"),
    ],
)
def test_language_aliases(language, expected):
    lang_key, _, _ = resolve_language_and_suffix(language, None, "x")
    assert lang_key == expected


def test_unknown_language_falls_back_to_detection_not_python():
    lang_key, _, suffix = resolve_language_and_suffix("klingon", None, "console.log(1)")
    assert (lang_key, suffix) == ("javascript", ".js")


def test_unknown_language_uses_filename_extension():
    lang_key, _, suffix = resolve_language_and_suffix("klingon", "app.rb", "x")
    assert (lang_key, suffix) == ("ruby", ".rb")


def test_auto_with_pasted_javascript_uses_js_suffix():
    assert resolve_language_and_suffix("auto", None, "console.log(1)")[2] == ".js"


def test_explicit_language_wins_over_filename():
    lang_key, _, suffix = resolve_language_and_suffix("csharp", "x.py", "")
    assert (lang_key, suffix) == ("csharp", ".cs")


def test_filename_extension_preserved_when_it_matches():
    assert resolve_language_and_suffix(None, "View.cshtml", "")[2] == ".cshtml"
    assert resolve_language_and_suffix(None, "web.config", "")[2] == ".config"


def test_existing_csharp_detection_still_works():
    assert resolve_language_and_suffix("auto", None, "using System;")[0] == "csharp"
