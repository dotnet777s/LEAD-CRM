from django.db import migrations

from captacao import textos_padrao as t


def trocar(apps, schema_editor):
    """Só troca quem ainda está com o texto original; o que a loja editou não é tocado."""
    Passo, Agenda, Config = apps.get_model("captacao", "FollowUpPasso"), apps.get_model("captacao", "AgendaConfig"), apps.get_model("captacao", "FollowUpConfig")
    for novo, antigo in zip(t.PASSOS, t.ANTIGOS_PASSOS):
        Passo.objects.filter(ordem=novo["ordem"], variantes=antigo).update(variantes=novo["variantes"])
    for a in Agenda.objects.all():
        if a.txt_confirmacao == t.ANTIGOS_CONFIRMACAO:
            a.txt_confirmacao = t.CONFIRMACAO
        if a.txt_lembrete == t.ANTIGOS_LEMBRETE:
            a.txt_lembrete = t.LEMBRETE
        if a.txt_pos == t.ANTIGOS_POS:
            a.txt_pos = t.POS
        a.save()
    Config.objects.filter(texto_portal=t.ANTIGO_TEXTO_PORTAL).update(texto_portal=t.TEXTO_PORTAL)


class Migration(migrations.Migration):
    dependencies = [("captacao", "0019_textos_com_quebra_de_linha")]
    operations = [migrations.RunPython(trocar, migrations.RunPython.noop)]
