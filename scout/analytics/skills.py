"""Skill canonicalisation and counting.

Two layers of merging:
1. The extraction prompt asks the LLM for canonical names ("PostgreSQL", not "postgres db").
2. Deterministic: a normalised key (lower-case, punctuation stripped) plus an alias table,
   so "Postgres", "PostgreSQL" and "psql" always land on one skill, whatever the LLM did.

Each skill is counted at most once per posting.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Iterable, Optional

from scout.models import PostingSignals, SkillStat

_ALIAS_GROUPS: dict[str, list[str]] = {
    "PostgreSQL": ["postgres", "postgresql", "psql", "postgressql", "postgre"],
    "MySQL": ["mysql"],
    "SQL Server": ["mssql", "sqlserver", "microsoftsqlserver", "mssqlserver", "tsql", "t-sql"],
    "SQL": ["sql", "structuredquerylanguage", "sqlqueries", "advancedsql", "sqlprogramming"],
    "NoSQL": ["nosql"],
    "MongoDB": ["mongodb", "mongo"],
    "JavaScript": ["js", "javascript", "es6", "ecmascript", "vanillajs"],
    "TypeScript": ["ts", "typescript"],
    "Node.js": ["nodejs", "node", "nodejsdevelopment"],
    "React": ["react", "reactjs", "reactjsdevelopment"],
    "Angular": ["angular", "angularjs"],
    "Vue.js": ["vue", "vuejs"],
    "Python": ["python", "python3", "pythonprogramming"],
    "R": ["r", "rprogramming", "rlanguage", "rstudio"],
    "Java": ["java", "corejava", "java8"],
    "Go": ["golang", "go"],
    "C#": ["c#", "csharp"],
    "C++": ["c++", "cpp"],
    ".NET": ["net", "dotnet", "netcore", "aspnet", "aspnetcore"],
    "AWS": ["aws", "amazonwebservices"],
    "GCP": ["gcp", "googlecloud", "googlecloudplatform"],
    "Azure": ["azure", "microsoftazure"],
    "Kubernetes": ["k8s", "kubernetes"],
    "Docker": ["docker", "containers", "containerization", "containerisation"],
    "CI/CD": ["cicd", "ci/cd", "continuousintegration", "cicdpipelines"],
    "Git": ["git", "versioncontrol"],
    "Excel": ["excel", "msexcel", "microsoftexcel", "advancedexcel", "excelvba"],
    "Power BI": ["powerbi", "microsoftpowerbi", "msbi"],
    "Tableau": ["tableau"],
    "Looker Studio": ["lookerstudio", "googledatastudio", "datastudio"],
    "Machine Learning": ["ml", "machinelearning"],
    "Deep Learning": ["dl", "deeplearning"],
    "AI": ["ai", "artificialintelligence"],
    "NLP": ["nlp", "naturallanguageprocessing"],
    "LLMs": ["llm", "llms", "largelanguagemodels"],
    "Generative AI": ["genai", "generativeai"],
    "Statistics": ["statistics", "statisticalanalysis", "statisticalmodelling", "statisticalmodeling"],
    "Data Visualization": ["datavisualization", "datavisualisation", "dataviz", "visualization", "visualisation"],
    "ETL": ["etl", "etlpipelines", "elt"],
    "Apache Spark": ["spark", "apachespark"],
    "Airflow": ["airflow", "apacheairflow"],
    "BigQuery": ["bigquery", "googlebigquery"],
    "scikit-learn": ["scikitlearn", "sklearn"],
    "REST APIs": ["rest", "restapi", "restapis", "restful", "restfulapis", "restfulservices"],
    "HTML": ["html", "html5"],
    "CSS": ["css", "css3"],
    "Communication": [
        "communication", "communicationskills", "verbalandwrittencommunication",
        "excellentcommunication", "writtenandverbalcommunication", "strongcommunication",
    ],
    "Stakeholder Management": ["stakeholdermanagement", "stakeholderengagement"],
    "Problem Solving": ["problemsolving", "analyticalproblemsolving"],
    "Agile": ["agile", "agilemethodologies", "agilemethodology"],
}

ALIASES: dict[str, str] = {k: canon for canon, keys in _ALIAS_GROUPS.items() for k in keys}

_NOISE = {"", "experience", "skills", "degree", "bachelorsdegree", "teamplayer", "na", "none", "other"}


def skill_key(name: str) -> str:
    s = name.lower().strip()
    s = re.sub(r"\b(skills?|knowledge of|proficiency in|experience with|experience in)\b", "", s)
    s = s.replace("&", "and")
    return re.sub(r"[^a-z0-9+#/]", "", s).strip("/")


def canonical_name(name: str) -> Optional[str]:
    """Alias canonical name, or None if the string is noise. Unknown skills return ''."""
    key = skill_key(name)
    if key in _NOISE or len(name) > 50:
        return None
    return ALIASES.get(key, "")


def is_role_echo(name: str, role: str) -> bool:
    """True for the job itself dressed up as a skill: "BI Analyst" or "Data analysis" for a Data Analyst."""
    words = role.lower().split()
    if not words:
        return False
    key, head = skill_key(name), words[-1]
    field = {"analyst": "analysis", "engineer": "engineering", "developer": "development",
             "designer": "design", "manager": "management"}.get(head)
    if name.lower().split()[-1:] == [head]:
        return True
    return bool(field) and key == skill_key(" ".join(words[:-1] + [field]))


def count_skills(signals: Iterable[PostingSignals], denominator: int, top_n: int = 15,
                 role: str = "") -> list[SkillStat]:
    surface_forms: dict[str, Counter] = defaultdict(Counter)
    postings_by_key: dict[str, list[str]] = defaultdict(list)

    for sig in signals:
        seen: set[str] = set()
        for raw in sig.skills:
            raw = raw.strip()
            canon = canonical_name(raw)
            if canon is None or is_role_echo(raw, role):
                continue
            key = skill_key(canon) if canon else skill_key(raw)
            if key in seen:
                continue  # once per posting
            seen.add(key)
            surface_forms[key][canon or raw] += 1
            postings_by_key[key].append(sig.posting_id)

    stats = []
    for key, ids in postings_by_key.items():
        forms = surface_forms[key]
        canon = ALIASES.get(key) or forms.most_common(1)[0][0]
        canon = canon[:1].upper() + canon[1:]  # 'data quality' -> 'Data quality'
        stats.append(
            SkillStat(
                name=canon,
                count=len(ids),
                share=len(ids) / denominator if denominator else 0.0,
                variants=sorted(forms),
                example_posting_ids=ids[:5],
            )
        )
    stats.sort(key=lambda s: (-s.count, s.name.lower()))
    return stats[:top_n]
