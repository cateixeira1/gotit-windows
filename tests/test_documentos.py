"""Nomes da tela: "documento" (folha A4) e "nota" (a antiga nota simples)."""
import model


def test_words_follow_the_kind():
    doc = model.new_document("Documento 1")
    note = model.new_document("Nota 1", simple=True)
    assert model.words(doc).g("este documento", "esta nota") == "este documento" and model.words(doc).g("salvo", "salva") == "salvo"
    assert model.words(note).g("este documento", "esta nota") == "esta nota" and model.words(note).g("salvo", "salva") == "salva"
    assert model.words(note).Noun == "Nota" and model.words(None).Noun == "Documento"
    assert model.words(model.normalize(note)).simple


def test_editor_menu_says_nota_for_a_simple_note():
    import inspect
    import editor
    src = inspect.getsource(editor)
    # 0.7.0: frases inteiras para cada tipo (a tradução não junta pedaços)
    assert '"Duplicar o documento", "Duplicar a nota"' in src
