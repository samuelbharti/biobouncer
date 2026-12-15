"""Offline, species-aware validation for Ensembl in pattern mode."""

import pytest

import biobouncer
from biobouncer._pattern import _ensembl_id_prefix

HUMAN = "ENSG00000139618"
MOUSE = "ENSMUSG00000059552"
RAT = "ENSRNOG00000010756"


def _check(ident, species, source_db="ensembl"):
    return biobouncer.check_id(
        ident, source_db=source_db, how="pattern", species=species
    )[0]


def test_human_id_with_human_species_is_valid():
    res = _check(HUMAN, "homo_sapiens")
    assert res.valid is True
    assert res.normalized == HUMAN
    assert res.suggestion is None


def test_mouse_id_with_human_species_is_invalid():
    res = _check(MOUSE, "homo_sapiens")
    assert res.valid is False
    assert res.normalized is None
    assert res.suggestion is None


def test_human_id_with_taxon_species_is_valid():
    res = _check(HUMAN, 9606)
    assert res.valid is True
    assert res.normalized == HUMAN


@pytest.mark.parametrize(
    "species", ["mus_musculus", "Mus_Musculus", "mouse", "MOUSE", 10090, "10090"]
)
def test_species_by_name_common_name_or_taxon(species):
    res = _check(MOUSE, species)
    assert res.valid is True
    assert res.species == "mus_musculus"
    assert _check(HUMAN, species).valid is False


def test_numpy_integer_taxon_is_accepted():
    np = pytest.importorskip("numpy")
    assert _check(HUMAN, np.int64(9606)).species == "homo_sapiens"


@pytest.mark.parametrize("species", ["platypus", 12345, "", "9606.0", 9606.0, True])
def test_unknown_species_raises(species):
    with pytest.raises(biobouncer.UnknownSpeciesError) as excinfo:
        _check(HUMAN, species)
    assert isinstance(excinfo.value, ValueError)


def test_unknown_species_message_lists_what_is_accepted():
    with pytest.raises(biobouncer.UnknownSpeciesError) as excinfo:
        _check(HUMAN, "platypus")
    assert str(excinfo.value) == (
        "Unknown species 'platypus' for 'ensembl'. Use one of: "
        "homo_sapiens (human, taxon 9606), mus_musculus (mouse, taxon 10090), "
        "rattus_norvegicus (rat, taxon 10116), danio_rerio (zebrafish, taxon 7955), "
        "gallus_gallus (chicken, taxon 9031), bos_taurus (cow, taxon 9913), "
        "sus_scrofa (pig, taxon 9823), canis_lupus_familiaris (dog, taxon 9615)."
    )
    with pytest.raises(biobouncer.UnknownSpeciesError, match="Unknown species 12345"):
        _check(HUMAN, 12345)


def test_unknown_species_raises_before_any_check():
    with pytest.raises(biobouncer.UnknownSpeciesError):
        biobouncer.check_id([None], "uniprot", how="pattern", species="platypus")


def test_versioned_id_is_checked_by_its_base_species():
    assert _check(MOUSE + ".3", "mouse").valid is True
    assert _check(MOUSE + ".3", "human").valid is False


def test_lowercase_mouse_id_suggests_when_species_matches():
    res = _check(MOUSE.lower(), "mus_musculus")
    assert res.valid is False
    assert res.normalized is None
    assert res.suggestion == MOUSE


def test_lowercase_mouse_id_no_suggestion_when_species_mismatches():
    res = _check(MOUSE.lower(), "homo_sapiens")
    assert res.valid is False
    assert res.normalized is None
    assert res.suggestion is None


def test_rat_id_with_human_species_is_invalid():
    res = _check(RAT, "homo_sapiens")
    assert res.valid is False
    assert res.normalized is None
    assert res.suggestion is None


def test_lowercase_rat_id_suggests_when_species_matches():
    res = _check(RAT.lower(), "rattus_norvegicus")
    assert res.valid is False
    assert res.suggestion == RAT


def test_non_species_aware_source_ignores_species():
    with pytest.warns(biobouncer.SpeciesIgnoredWarning) as record:
        res = biobouncer.check_id(
            ["MONDO:0005148", "MONDO:0018076"], "mondo", species="homo_sapiens"
        )
    assert [r.valid for r in res] == [True, True]
    assert all(r.species is None for r in res)
    # One warning per call, not one per id, naming the source.
    assert len(record) == 1
    assert str(record[0].message) == (
        "The species argument is ignored for 'mondo', which does not check species."
    )
    assert issubclass(biobouncer.SpeciesIgnoredWarning, UserWarning)


def test_no_species_no_warning(recwarn):
    biobouncer.check_id("MONDO:0005148", "mondo")
    assert not [w for w in recwarn if w.category is biobouncer.SpeciesIgnoredWarning]


def test_ensembl_id_prefix_extraction():
    assert _ensembl_id_prefix("ENSG00000139618") == ""
    assert _ensembl_id_prefix("ENSMUSG00000059552") == "MUS"
    assert _ensembl_id_prefix("ENSRNOG00000010756") == "RNO"
    assert _ensembl_id_prefix("MONDO:0005148") is None


@pytest.mark.parametrize("call", ["check_id", "report", "is_valid_id"])
def test_species_warning_points_at_the_caller(call):
    with pytest.warns(biobouncer.SpeciesIgnoredWarning) as record:
        getattr(biobouncer, call)(["MONDO:0005148"], "mondo", species="human")
    assert record[0].filename == __file__
