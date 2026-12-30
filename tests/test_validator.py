"""
tests/test_validator.py - unit tests for fs_org_kit.validator

Run with: python -m pytest tests/test_validator.py -v
Or simply: python -m pytest tests/
"""

from pathlib import Path

import pytest

from fs_org_kit.param_refs import expand_params

from conftest import minimal_meta, validate

BOILERPLATE_TAIL = """
[paths.attributes.group]
names = ["lifecycle", "origin"]
multi = ["origin"]
required = ["lifecycle", "origin"]

[enums.group.lifecycle]
ongoing = "x"
archival = "x"

[enums.group.origin]
self = "x"

[tags]
[abbreviations]
[folders.attributes]
names = []
[folders.reserved]
"""

BOILERPLATE_HEAD = 'root = "~/usr/"\n\n' + minimal_meta()


class TestValidatorBaseline:
    """Baseline: valid standard with one rule attachment."""

    def test_valid_standard(self, tmp_path):
        """A valid standard with one rule attachment should produce no errors."""
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose", "notes", "use_for", "not_for", "see_also"]
required = ["purpose"]

[paths."media/img/"]
purpose = "Personal photos"
notes = ""
use_for = ["photos"]
not_for = [""]
see_also = ""

[paths."media/img/".group]
lifecycle = "ongoing"
origin = ["self"]

[[paths."media/img/".rules.file-extensions-v1]]
reason = "keep images to known formats"

[paths."media/img/".rules.file-extensions-v1.params]
allowed = ["jpg", "png", "gif"]
"""
            + BOILERPLATE_TAIL
        )

        issues, _ = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error"]
        assert errors == [], f"Expected no errors, got: {errors}"

        warnings = [i for i in issues if i.level == "warning"]
        assert len(warnings) >= 1
        assert any("empty" in w.message for w in warnings)


class TestValidatorMeta:
    """meta.standard_version is user-owned bookkeeping: no relationship to
    meta.schema_version's major, no required major.minor shape."""

    def test_standard_version_major_may_differ_from_schema(self, tmp_path):
        standard_toml = (
            'root = "~/usr/"\n\n'
            + minimal_meta(standard_version="47.3")
            + """
[paths.attributes]
names = []
"""
            + BOILERPLATE_TAIL
        )

        issues, _ = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error"]
        assert errors == [], f"Expected no errors, got: {errors}"

    def test_standard_version_free_form_no_format_lint(self, tmp_path):
        standard_toml = (
            'root = "~/usr/"\n\n'
            + minimal_meta(standard_version="March 2026 edition")
            + """
[paths.attributes]
names = []
"""
            + BOILERPLATE_TAIL
        )

        issues, _ = validate(standard_toml, tmp_path)
        assert not any(i.code == "version-format" and "standard_version" in i.location for i in issues)

    def test_an_unsupported_major_is_refused_without_a_minor_too(self, tmp_path):
        standard_toml = (BOILERPLATE_HEAD + BOILERPLATE_TAIL).replace('schema_version = "2.0"', 'schema_version = "3"')
        issues, _ = validate(standard_toml, tmp_path)
        assert any(i.level == "error" and "isn't supported" in i.message for i in issues)

    def test_schema_version_still_gets_format_lint(self, tmp_path):
        standard_toml = (
            """root = "~/usr/"

[meta]
schema_version = "not-a-version"
standard_version = "2.0"
schema_date = "2026-01-01"
standard_date = "2026-01-01"

[paths.attributes]
names = []
"""
            + BOILERPLATE_TAIL
        )

        issues, _ = validate(standard_toml, tmp_path)
        matching = [i for i in issues if i.code == "version-format"]
        assert len(matching) == 1
        assert matching[0].location == "meta.schema_version"


class TestValidatorRuleAttachmentErrors:
    """Rule attachment validation: unknown rule, scope mismatch, missing reason, unknown param."""

    def test_unknown_rule(self, tmp_path):
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[paths."test/"]
purpose = "Test path"

[paths."test/".group]
lifecycle = "ongoing"
origin = ["self"]

[[paths."test/".rules.nonexistent-rule-v1]]
reason = "testing unknown rule"
"""
            + BOILERPLATE_TAIL
        )

        issues, _ = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error" and "nonexistent" in i.message]
        assert len(errors) == 1
        assert "not found" in errors[0].message

    def test_scope_mismatch(self, tmp_path):
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[[paths.cross]]
paths = ["a/", "b/"]

[[paths.cross.rules.file-extensions-v1]]
reason = "testing scope mismatch"

[paths."a/"]
purpose = "A"

[paths."a/".group]
lifecycle = "ongoing"
origin = ["self"]

[paths."b/"]
purpose = "B"

[paths."b/".group]
lifecycle = "ongoing"
origin = ["self"]
"""
            + BOILERPLATE_TAIL
        )

        issues, _ = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error" and "scope" in i.message]
        assert len(errors) == 1
        assert "single" in errors[0].message
        assert "paths.cross" in errors[0].message

    def test_missing_reason(self, tmp_path):
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[paths."test/"]
purpose = "Test"

[paths."test/".group]
lifecycle = "ongoing"
origin = ["self"]

[[paths."test/".rules.file-extensions-v1]]
reason = ""
"""
            + BOILERPLATE_TAIL
        )

        issues, _ = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error" and "reason" in i.message]
        assert len(errors) == 1

    def test_unknown_param(self, tmp_path):
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[paths."test/"]
purpose = "Test"

[paths."test/".group]
lifecycle = "ongoing"
origin = ["self"]

[[paths."test/".rules.file-extensions-v1]]
reason = "test unknown param"

[paths."test/".rules.file-extensions-v1.params]
allowed = ["jpg"]
typo_param = "this doesn't exist"
"""
            + BOILERPLATE_TAIL
        )

        issues, _ = validate(standard_toml, tmp_path)
        warnings = [i for i in issues if i.level == "warning" and i.code == "unknown-param"]
        assert len(warnings) == 1
        assert "typo_param" in warnings[0].message

    def test_a_param_beside_reason_is_an_error(self, tmp_path):
        """It never reaches the rule, so --fix would act on what an
        `exclude` written there was meant to protect."""
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose"]

[paths."test/"]
purpose = "Test"

[[paths."test/".rules.staleness-v1]]
reason = "r"
exclude = ["_*"]
params = {mode = "stale", threshold = "90d", destination = "arch"}
"""
            + BOILERPLATE_TAIL
        )

        issues, _ = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error" and i.location.endswith(".exclude")]
        assert len(errors) == 1
        assert "`params`" in errors[0].message


class TestValidatorPatternKeys:
    """Glob-style [paths."..."] keys (fs_org_kit.path_patterns) - the
    overlap check is a pure string comparison, no filesystem access."""

    def test_pattern_key_alone_is_fine(self, tmp_path):
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[paths."clients/*/"]
purpose = "One client's workspace"

[paths."clients/*/".group]
lifecycle = "ongoing"
origin = ["self"]
"""
            + BOILERPLATE_TAIL
        )

        issues, _ = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error"]
        assert errors == [], f"Expected no errors, got: {errors}"

    def test_pattern_overlapping_literal_is_error(self, tmp_path):
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[paths."clients/*/"]
purpose = "One client's workspace"

[paths."clients/*/".group]
lifecycle = "ongoing"
origin = ["self"]

[paths."clients/acme/"]
purpose = "Acme specifically"

[paths."clients/acme/".group]
lifecycle = "ongoing"
origin = ["self"]
"""
            + BOILERPLATE_TAIL
        )

        issues, _ = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error" and "overlap" in i.message.lower()]
        assert len(errors) == 1
        assert "clients/*/" in errors[0].location or "clients/*/" in errors[0].message

    def test_two_non_overlapping_patterns_are_fine(self, tmp_path):
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[paths."clients/*/"]
purpose = "Client workspace"

[paths."clients/*/".group]
lifecycle = "ongoing"
origin = ["self"]

[paths."vendors/*/"]
purpose = "Vendor workspace"

[paths."vendors/*/".group]
lifecycle = "ongoing"
origin = ["self"]
"""
            + BOILERPLATE_TAIL
        )

        issues, _ = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error" and "overlap" in i.message.lower()]
        assert errors == []

    def test_literal_overriding_pattern_via_inherit_is_sanctioned(self, tmp_path):
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[paths."clients/*/"]
purpose = "A client's workspace"

[paths."clients/*/".group]
lifecycle = "ongoing"
origin = ["self"]

[paths."clients/acme/"]
purpose = "Acme specifically"

[paths."clients/acme/".group]
lifecycle = "ongoing"
origin = ["self"]

[paths."clients/acme/".inherit]
attributes = "clients/*/"
group = "clients/*/"
"""
            + BOILERPLATE_TAIL
        )

        issues, _ = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error" and "overlap" in i.message.lower()]
        assert errors == []

    def test_literal_overlapping_pattern_without_inherit_is_still_error(self, tmp_path):
        """Merely overlapping isn't enough to be sanctioned - the literal
        must explicitly reference the pattern via inherit."""
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[paths."clients/*/"]
purpose = "A client's workspace"

[paths."clients/*/".group]
lifecycle = "ongoing"
origin = ["self"]

[paths."clients/acme/"]
purpose = "Acme specifically, no inherit link"

[paths."clients/acme/".group]
lifecycle = "ongoing"
origin = ["self"]
"""
            + BOILERPLATE_TAIL
        )

        issues, _ = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error" and "overlap" in i.message.lower()]
        assert len(errors) == 1

    def test_two_overlapping_patterns_never_sanctioned(self, tmp_path):
        """Two patterns have no override mechanism, inherit or otherwise -
        always an error."""
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[paths."clients/*/"]
purpose = "A"

[paths."clients/*/".group]
lifecycle = "ongoing"
origin = ["self"]

[paths."clients/a*/"]
purpose = "B"

[paths."clients/a*/".group]
lifecycle = "ongoing"
origin = ["self"]

[paths."clients/a*/".inherit]
attributes = "clients/*/"
group = "clients/*/"
"""
            + BOILERPLATE_TAIL
        )

        issues, _ = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error" and "overlap" in i.message.lower()]
        assert len(errors) == 1

    def test_two_distinct_literals_never_flagged(self, tmp_path):
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[paths."a/"]
purpose = "A"

[paths."a/".group]
lifecycle = "ongoing"
origin = ["self"]

[paths."b/"]
purpose = "B"

[paths."b/".group]
lifecycle = "ongoing"
origin = ["self"]
"""
            + BOILERPLATE_TAIL
        )

        issues, _ = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error" and "overlap" in i.message.lower()]
        assert errors == []


class TestValidatorInheritance:
    """Path/folder inheritance integration - resolve_entries wired into the validator."""

    def test_inherited_attributes_satisfy_required_fields(self, tmp_path):
        """A field only present via inheritance must NOT be flagged missing."""
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[paths."active/x/"]
purpose = "Active"

[paths."active/x/".group]
lifecycle = "ongoing"
origin = ["self"]

[paths."archive/x/".group]
lifecycle = "archival"


[paths."archive/x/".inherit]
attributes = "active/x/"
group = "active/x/"
"""
            + BOILERPLATE_TAIL
        )

        issues, validator = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error"]
        assert errors == [], errors
        assert validator.resolved_paths["archive/x/"].attributes["purpose"] == "Active"

    def test_undefined_inherit_reference_is_error(self, tmp_path):
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[paths."x/".group]
lifecycle = "ongoing"
origin = ["self"]

[paths."x/".inherit]
attributes = "nonexistent/"
group = "nonexistent/"
"""
            + BOILERPLATE_TAIL
        )

        issues, _ = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error" and "unknown paths key" in i.message]
        assert errors

    def test_inherit_cycle_is_error(self, tmp_path):
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[paths."a/".inherit]
attributes = "b/"
group = "b/"

[paths."b/".inherit]
attributes = "a/"
group = "a/"
"""
            + BOILERPLATE_TAIL
        )

        issues, _ = validate(standard_toml, tmp_path)
        cycle_errors = [i for i in issues if "cycle" in i.message]
        assert len(cycle_errors) >= 1

    def test_exclude_rules_actually_removes_rule_from_validation(self, tmp_path):
        """If a rule id is excluded, it shouldn't be validated (or required)
        on the inheriting entry at all."""
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[paths."parent/"]
purpose = "P"

[paths."parent/".group]
lifecycle = "ongoing"
origin = ["self"]

[[paths."parent/".rules.file-extensions-v1]]
reason = "r"

[paths."parent/".rules.file-extensions-v1.params]
allowed = ["jpg"]

[paths."child/"]
purpose = "C"

[paths."child/".group]
lifecycle = "ongoing"
origin = ["self"]

[paths."child/".inherit]
rules = "parent/"
exclude_rules = ["file-extensions-v1"]
"""
            + BOILERPLATE_TAIL
        )

        issues, validator = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error"]
        assert errors == [], errors
        assert validator.resolved_paths["child/"].rules == {}

    def test_purely_inherited_entry_not_flagged_as_orphaned(self, tmp_path):
        """A [paths."x/".inherit] entry with no other own fields is legitimate,
        not the 'rule attached to an undeclared path' mistake."""
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[paths."source/"]
purpose = "Source"

[paths."source/".group]
lifecycle = "ongoing"
origin = ["self"]

[paths."pure/".inherit]
attributes = "source/"
group = "source/"
"""
            + BOILERPLATE_TAIL
        )

        issues, _ = validate(standard_toml, tmp_path)
        orphan_errors = [i for i in issues if "isn't declared" in i.message]
        assert orphan_errors == []


class TestValidatorEntryFields:
    """An entry is checked against what its namespace declared - see
    fs_org_kit.fields. Nothing here is checked by name; every fixture
    declares the names it uses."""

    def _std(
        self,
        entry: str,
        declarations: str = """
[paths.attributes]
names = ["purpose", "notes"]
required = ["purpose"]
""",
    ) -> str:
        return BOILERPLATE_HEAD + declarations + entry + BOILERPLATE_TAIL

    def test_a_documentation_field_may_be_a_string_or_a_list(self, tmp_path):
        issues, _ = validate(
            self._std("""
[paths."x/"]
purpose = "X"
notes = ["one", "two"]

[paths."x/".group]
lifecycle = "ongoing"
origin = ["self"]
"""),
            tmp_path,
        )
        assert [i for i in issues if i.level == "error"] == []

    def test_a_documentation_field_of_another_type_is_an_error(self, tmp_path):
        issues, _ = validate(
            self._std("""
[paths."x/"]
purpose = "X"
notes = 42

[paths."x/".group]
lifecycle = "ongoing"
origin = ["self"]
"""),
            tmp_path,
        )
        errors = [i for i in issues if i.level == "error" and i.location == 'paths."x/".notes']
        assert len(errors) == 1

    def test_a_required_field_left_empty_is_an_error(self, tmp_path):
        issues, _ = validate(
            self._std("""
[paths."x/"]
purpose = ""

[paths."x/".group]
lifecycle = "ongoing"
origin = ["self"]
"""),
            tmp_path,
        )
        assert 'paths."x/".purpose' in [i.location for i in issues if i.level == "error"]

    def test_a_field_the_namespace_never_declared_is_flagged(self, tmp_path):
        issues, _ = validate(
            self._std("""
[paths."x/"]
purpose = "X"
invented = "who is this for?"

[paths."x/".group]
lifecycle = "ongoing"
origin = ["self"]
"""),
            tmp_path,
        )
        warnings = [i for i in issues if i.level == "warning" and i.location == 'paths."x/".invented']
        assert len(warnings) == 1
        assert warnings[0].code == "unknown-path-field"

    def test_a_grouping_value_outside_its_vocabulary_is_an_error(self, tmp_path):
        issues, _ = validate(
            self._std("""
[paths."x/"]
purpose = "X"

[paths."x/".group]
lifecycle = "made-up"
origin = ["self"]
"""),
            tmp_path,
        )
        errors = [i for i in issues if i.level == "error" and i.location == 'paths."x/".group.lifecycle']
        assert len(errors) == 1
        assert "enums.group.lifecycle" in errors[0].message

    def test_a_single_valued_grouping_field_given_a_list_is_an_error(self, tmp_path):
        issues, _ = validate(
            self._std("""
[paths."x/"]
purpose = "X"

[paths."x/".group]
lifecycle = ["ongoing", "archival"]
origin = ["self"]
"""),
            tmp_path,
        )
        errors = [i for i in issues if i.level == "error" and i.location == 'paths."x/".group.lifecycle']
        assert len(errors) == 1
        assert "group.multi" in errors[0].message

    def test_a_multi_valued_grouping_field_given_a_scalar_is_an_error(self, tmp_path):
        issues, _ = validate(
            self._std("""
[paths."x/"]
purpose = "X"

[paths."x/".group]
lifecycle = "ongoing"
origin = "self"
[folders]
"""),
            tmp_path,
        )
        errors = [i for i in issues if i.level == "error" and i.location == 'paths."x/".group.origin']
        assert len(errors) == 1

    def test_a_grouping_field_with_no_vocabulary_warns_once_and_accepts_anything(self, tmp_path):
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[paths.attributes.group]
names = ["stage"]

[paths."x/"]
purpose = "X"

[paths."x/".group]
stage = "anything at all"

[enums.group.lifecycle]
ongoing = "x"
[tags]
[abbreviations]
[folders]
"""
        )
        issues, _ = validate(standard_toml, tmp_path)
        assert [i for i in issues if i.level == "error"] == []
        warnings = [i for i in issues if i.code == "missing-grouping-enum"]
        assert [w.location for w in warnings] == ["enums.group.stage"]


class TestValidatorFolders:
    """folders.doc / folders.group / folders.reserved.* - the same two
    declarations as paths, read independently."""

    def test_folders_declares_its_own_fields(self, tmp_path):
        """A name that's fine on a path is unknown on a reserved folder
        unless the folders namespace declared it too - the field lists are
        per namespace, even though the vocabularies aren't."""
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose", "notes"]

[folders.attributes]
names = ["purpose"]

[folders.reserved."_archive"]
purpose = "Archive"
notes = "declared for paths, not for folders"

[enums.group.lifecycle]
ongoing = "x"
[enums.group.origin]
self = "x"
[tags]
[abbreviations]
"""
        )
        issues, _ = validate(standard_toml, tmp_path)
        warnings = [i for i in issues if i.location == 'folders.reserved."_archive".notes']
        assert len(warnings) == 1

    def test_reserved_entries_with_no_declaration_at_all_are_flagged(self, tmp_path):
        """Undeclared means both unchecked and unrendered - the generated
        docs would show these entries as names alone."""
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = []

[folders.reserved."_archive"]
purpose = "Archive"

[enums.group.lifecycle]
ongoing = "x"
[tags]
[abbreviations]
[folders]
"""
        )
        issues, _ = validate(standard_toml, tmp_path)
        warnings = [i for i in issues if i.location == "folders.attributes.names"]
        assert len(warnings) == 1

    def test_folders_groups_against_the_shared_vocabulary(self, tmp_path):
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = []

[folders.attributes]
names = ["purpose"]

[folders.attributes.group]
names = ["visibility"]
required = ["visibility"]

[folders.reserved."_archive"]
purpose = "Archive"

[folders.reserved."_archive".group]
visibility = "shared"

[folders.reserved."_secret"]
purpose = "Secret"

[folders.reserved."_secret".group]
visibility = "unlisted"

[enums.group.visibility]
shared = "x"
private = "x"
[tags]
[abbreviations]
"""
        )
        issues, _ = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error"]
        assert [e.location for e in errors] == ['folders.reserved."_secret".group.visibility']
        assert "enums.group.visibility" in errors[0].message

    def test_unknown_field_on_reserved_folder(self, tmp_path):
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = []

[folders.attributes]
names = ["purpose"]
required = ["purpose"]

[folders.reserved."_archive"]
purpose = "Archive"
not_a_real_field = "oops"

[enums.group.lifecycle]
archival = "x"
[enums.group.origin]
self = "x"
[tags]
[abbreviations]
"""
        )
        issues, _ = validate(standard_toml, tmp_path)
        warnings = [i for i in issues if i.level == "warning" and "not_a_real_field" in i.location]
        assert len(warnings) == 1


class TestValidatorParamRefs:
    """{ref = "dotted.path"} param values (fs_org_kit.param_refs), wired
    into rule-instance validation."""

    def test_ref_to_folders_reserved_resolves_with_no_error(self, tmp_path):
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = []

[folders.attributes]
names = ["purpose"]
required = ["purpose"]

[folders.reserved]
prefix = "_"

[folders.reserved."_archive"]
purpose = "Archive"

[[folders.rules.uncataloged-reserved-v1]]
reason = "catch stray reserved-looking folders"

[folders.rules.uncataloged-reserved-v1.params]
cataloged = { ref = "folders.reserved" }

[enums.group.lifecycle]
archival = "x"
[enums.group.origin]
self = "x"
[tags]
[abbreviations]
"""
        )
        issues, _ = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error"]
        assert errors == [], f"Expected no errors, got: {errors}"

    def test_ref_to_abbreviations_resolves_with_no_error(self, tmp_path):
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = []

[paths."notes/"]
purpose = "Notes"

[paths."notes/".group]
lifecycle = "ongoing"
origin = ["self"]

[[paths."notes/".rules.spelling-abbreviations-v1]]
reason = "catch typos"

[paths."notes/".rules.spelling-abbreviations-v1.params]
abbreviations = { ref = "abbreviations" }

[enums.group.lifecycle]
ongoing = "x"
[enums.group.origin]
self = "x"
[tags]

[abbreviations]
arch = "Archive"

[folders]
purpose = "x"
names = []
[folders.reserved]
"""
        )
        issues, _ = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error"]
        assert errors == [], f"Expected no errors, got: {errors}"

    def test_broken_ref_is_error(self, tmp_path):
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = []

[paths."notes/"]
purpose = "Notes"

[paths."notes/".group]
lifecycle = "ongoing"
origin = ["self"]

[[paths."notes/".rules.spelling-abbreviations-v1]]
reason = "catch typos"

[paths."notes/".rules.spelling-abbreviations-v1.params]
abbreviations = { ref = "no.such.table" }
"""
            + BOILERPLATE_TAIL
        )
        issues, _ = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error" and "no.such.table" in i.message]
        assert len(errors) == 1

    def test_ref_satisfies_required_param_with_no_default(self, tmp_path):
        """`cataloged` has no default in uncataloged-reserved-v1's manifest -
        a {ref: ...} value must count as "supplied", same as a literal."""
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = []

[paths."x/"]
purpose = "X"

[paths."x/".group]
lifecycle = "ongoing"
origin = ["self"]

[[paths."x/".rules.uncataloged-reserved-v1]]
reason = "test"

[paths."x/".rules.uncataloged-reserved-v1.params]
cataloged = { ref = "folders.reserved" }
"""
            + BOILERPLATE_TAIL
        )
        issues, _ = validate(standard_toml, tmp_path)
        errors = [i for i in issues if i.level == "error" and "missing required param" in i.message]
        assert errors == []


class TestValidatorTags:
    """[tags."<ns>"] declares a vocabulary that things on disk carry.
    Checked for shape only - a rule receiving a namespace needs to know
    what it's getting, and nothing more is the validator's business."""

    def _std(self, tags_toml: str, tmp_path: Path):
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = []

[paths.attributes.group]
names = []

[enums]

[folders.attributes]
names = []
[folders.reserved]
[abbreviations]
"""
            + tags_toml
        )
        return validate(standard_toml, tmp_path)

    def test_a_well_formed_namespace_is_clean(self, tmp_path):
        issues, _ = self._std(
            """
[tags.state]
description = "Where a unit of work stands."
multi = false

[tags.state.values]
abandoned = "stopped deliberately"
complete = "finished"
""",
            tmp_path,
        )
        assert [i for i in issues if i.location.startswith("tags")] == []

    def test_tags_is_optional(self, tmp_path):
        """A standard that tags nothing omits the table entirely."""
        issues, _ = self._std("", tmp_path)
        assert [i for i in issues if i.location.startswith("tags")] == []

    def test_an_empty_tags_table_is_clean(self, tmp_path):
        issues, _ = self._std("[tags]\n", tmp_path)
        assert [i for i in issues if i.location.startswith("tags")] == []

    def test_the_pre_2_1_flat_form_is_an_error(self, tmp_path):
        """`state = "meaning"` was the whole grammar before namespaces -
        worth naming explicitly rather than reporting as a type error."""
        issues, _ = self._std('[tags]\nstate = "some meaning"\n', tmp_path)
        errors = [i for i in issues if i.level == "error"]
        assert [i.location for i in errors] == ["tags.state"]

    def test_an_unknown_namespace_key_warns(self, tmp_path):
        issues, _ = self._std(
            """
[tags.state]
mechanism = "xattr"

[tags.state.values]
complete = "finished"
""",
            tmp_path,
        )
        warnings = [i for i in issues if i.code == "unknown-tag-field"]
        assert [i.location for i in warnings] == ["tags.state.mechanism"]

    def test_a_namespace_with_no_values_warns(self, tmp_path):
        issues, _ = self._std("[tags.state]\nmulti = false\n", tmp_path)
        warnings = [i for i in issues if i.code == "empty-tag-vocabulary"]
        assert [i.location for i in warnings] == ["tags.state.values"]

    def test_a_non_boolean_multi_is_an_error(self, tmp_path):
        issues, _ = self._std(
            """
[tags.state]
multi = "no"

[tags.state.values]
complete = "finished"
""",
            tmp_path,
        )
        errors = [i for i in issues if i.level == "error"]
        assert [i.location for i in errors] == ["tags.state.multi"]

    def test_a_non_string_value_meaning_is_an_error(self, tmp_path):
        issues, _ = self._std(
            """
[tags.state.values]
complete = 3
""",
            tmp_path,
        )
        errors = [i for i in issues if i.level == "error"]
        assert [i.location for i in errors] == ["tags.state.values.complete"]

    def test_a_namespace_reaches_a_rule_whole(self, tmp_path):
        """The point of the section: one ref, no retyping, and the
        vocabulary arrives with its cardinality and its meanings."""
        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = []

[paths."notes/"]
purpose = "Notes"

[paths."notes/".group]
lifecycle = "ongoing"
origin = ["self"]

[[paths."notes/".rules.file-extensions-v1]]
reason = "stand-in for a tag-checking rule"

[paths."notes/".rules.file-extensions-v1.params]
allowed = { ref = "tags.state" }

[tags.state]
multi = false

[tags.state.values]
complete = "finished"
"""
            + BOILERPLATE_TAIL.replace("[tags]\n", "")
        )
        issues, validator = validate(standard_toml, tmp_path)
        assert [i for i in issues if i.level == "error"] == []

        expanded, errors = expand_params({"allowed": {"ref": "tags.state"}}, validator.data)
        assert errors == []
        assert expanded["allowed"] == {"multi": False, "values": {"complete": "finished"}}


class TestValidatorDiscoveryOptions:
    """include_external / bundled_rules_dir threaded through to discover_rules."""

    def test_include_external_makes_external_rule_attachable(self, tmp_path):
        ext_dir = tmp_path / "rules.external" / "only-external-v1"
        ext_dir.mkdir(parents=True)
        (ext_dir / "only-external-v1.toml").write_text(
            'version = "1.0"\npurpose = "p"\nscope = "single"\nprotocol_version = "1.0"\n[params]\nnames = []\n[params.defaults]\n'
        )
        (ext_dir / "only-external-v1-check.py").write_text('print("stub")')

        standard_toml = (
            BOILERPLATE_HEAD
            + """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[paths."x/"]
purpose = "X"

[paths."x/".group]
lifecycle = "ongoing"
origin = ["self"]

[[paths."x/".rules.only-external-v1]]
reason = "r"
"""
            + BOILERPLATE_TAIL
        )

        issues_without, _ = validate(standard_toml, tmp_path, include_external=False)
        assert any("not found in any rules tier" in i.message for i in issues_without if i.level == "error")

        issues_with, _ = validate(standard_toml, tmp_path, include_external=True)
        assert not any("not found in any rules tier" in i.message for i in issues_with if i.level == "error")


class TestValidatorMalformedShapes:
    """A table of the wrong shape is reported, never raised - and never
    passed through to the runner as something it can act on."""

    ATTRIBUTES = """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]
"""

    def errors_at(self, issues, location):
        return [i for i in issues if i.level == "error" and i.location == location]

    def test_cross_paths_as_a_string_is_an_error(self, tmp_path):
        """A bare string iterates as one-character strings - it must not
        pass as a list of paths and reach the runner as '~', '/', ..."""
        standard_toml = (
            BOILERPLATE_HEAD
            + self.ATTRIBUTES
            + """
[[paths.cross]]
paths = "~/Desktop/"
"""
            + BOILERPLATE_TAIL
        )
        issues, _ = validate(standard_toml, tmp_path)
        assert self.errors_at(issues, "paths.cross[0].paths")

    def test_cross_with_a_single_path_is_an_error(self, tmp_path):
        standard_toml = (
            BOILERPLATE_HEAD
            + self.ATTRIBUTES
            + """
[[paths.cross]]
paths = ["a/"]
"""
            + BOILERPLATE_TAIL
        )
        issues, _ = validate(standard_toml, tmp_path)
        errors = self.errors_at(issues, "paths.cross[0].paths")
        assert errors and "2 or more" in errors[0].message

    def test_a_pattern_in_cross_paths_is_an_error(self, tmp_path):
        """Nothing expands it, so the rule was handed a folder named "*"."""
        standard_toml = (
            BOILERPLATE_HEAD
            + self.ATTRIBUTES
            + """
[[paths.cross]]
paths = ["a/*/", "b/"]
"""
            + BOILERPLATE_TAIL
        )
        issues, _ = validate(standard_toml, tmp_path)
        errors = self.errors_at(issues, "paths.cross[0].paths")
        assert errors and "a/*/" in errors[0].message

    @pytest.mark.parametrize("other", ["b/../a/", "a", "~/usr/a/"])
    def test_two_spellings_of_one_folder_are_an_error(self, tmp_path, other):
        entries = "".join(
            f'''
[paths."{key}"]
purpose = "x"
group = {{lifecycle = "ongoing", origin = ["self"]}}
'''
            for key in ("a/", other, "c/")
        )
        issues, _ = validate(BOILERPLATE_HEAD + self.ATTRIBUTES + entries + BOILERPLATE_TAIL, tmp_path)
        errors = [i for i in issues if i.level == "error"]
        assert [i.location for i in errors] == [f'paths."{other}"']
        assert "same folder" in errors[0].message

    def test_cross_written_as_a_table_is_reported(self, tmp_path):
        """[paths.cross] instead of [[paths.cross]] parses as a table."""
        standard_toml = (
            BOILERPLATE_HEAD
            + self.ATTRIBUTES
            + """
[paths.cross]
paths = ["a/", "b/"]
"""
            + BOILERPLATE_TAIL
        )
        issues, _ = validate(standard_toml, tmp_path)
        errors = self.errors_at(issues, "paths.cross")
        assert errors and "[[paths.cross]]" in errors[0].message

    def test_a_reserved_name_with_a_slash_is_an_error(self, tmp_path):
        """Path keys end in a slash, folder names can't: it matched
        nothing, so its rules never ran."""
        standard_toml = (
            'root = "~/usr/"\n\n'
            + minimal_meta()
            + """
[paths]
[folders.attributes]
names = ["purpose"]
[folders.reserved."_arch/"]
purpose = "x"
[enums]
"""
        )
        issues, _ = validate(standard_toml, tmp_path)
        assert self.errors_at(issues, 'folders.reserved."_arch/"')

    @pytest.mark.parametrize("value", ["2026-01-01", "[2026-01-01T10:00:00]", '{ref = "abbreviations"}'])
    def test_a_date_in_a_param_is_an_error(self, tmp_path, value):
        """JSON has none, and params reach a rule as JSON: it used to
        validate and then crash the run."""
        standard_toml = (
            'root = "~/usr/"\n\n'
            + minimal_meta()
            + f"""
[paths]
[[folders.rules.file-extensions-v1]]
reason = "r"
params = {{allowed = {value}}}
[abbreviations]
since = 2026-01-01
[enums]
"""
        )
        issues, _ = validate(standard_toml, tmp_path)
        errors = self.errors_at(issues, "folders.rules.file-extensions-v1[0].params.allowed")
        assert errors and "quote it" in errors[0].message

    @pytest.mark.parametrize("location", ["paths", "folders"])
    def test_rules_attached_without_a_rule_id_are_reported(self, tmp_path, location):
        """[[folders.rules]] parses to a list, which attached nothing and
        passed as a clean run."""
        standard_toml = (
            'root = "~/usr/"\n\n'
            + minimal_meta()
            + f"""
[[{location}.rules]]
reason = "r"

[paths.attributes]
names = ["purpose"]

[folders.attributes]
names = ["purpose"]

[enums]
"""
        )
        issues, _ = validate(standard_toml, tmp_path)
        errors = self.errors_at(issues, f"{location}.rules")
        assert errors and f"[[{location}.rules.<rule-id>]]" in errors[0].message

    def test_a_top_level_section_that_isnt_a_table_is_reported(self, tmp_path):
        standard_toml = 'root = "~/usr/"\npaths = "x"\n\n' + minimal_meta() + "[folders]\n[enums]\n"
        issues, _ = validate(standard_toml, tmp_path)
        assert self.errors_at(issues, "paths")

    def test_a_hash_inside_a_quoted_key_is_not_a_comment(self):
        from fs_org_kit.validator import _index_source

        headers, _ = _index_source('[paths."C#/"]\npurpose = "x"\n')
        assert headers == {'paths."C#/"': [1]}

    def test_a_standard_that_isnt_utf8_is_a_load_error(self, tmp_path):
        from fs_org_kit.validator import StandardLoadError, load_standard

        std = tmp_path / "std.toml"
        std.write_bytes(b'root = "\xff\xfe/"\n')
        with pytest.raises(StandardLoadError, match="not UTF-8"):
            load_standard(std)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
