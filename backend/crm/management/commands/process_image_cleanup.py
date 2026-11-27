import json

from django.core.management.base import BaseCommand, CommandError

from crm.inventory.image_cleanup import process_pending_deletions, recover_expired_uploads
from crm.inventory.image_models import ImageDeletionJob


class Command(BaseCommand):
    help = "Recupera envios expirados e processa a fila de exclusão de imagens privadas."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100, help="Máximo de tarefas de exclusão nesta execução.")
        parser.add_argument("--force", action="store_true", help="Ignora o prazo de nova tentativa de tarefas livres.")

    def handle(self, *args, **options):
        limit = options["limit"]
        if limit < 1:
            raise CommandError("--limit deve ser maior que zero.")

        recovered = recover_expired_uploads(inline=False)
        result = process_pending_deletions(limit, force=options["force"])
        failures = ImageDeletionJob.objects.filter(completed_at__isnull=True).exclude(last_error="")
        result.update(
            recovered_uploads=recovered,
            failed=failures.count(),
            failed_job_ids=[str(pk) for pk in failures.order_by("next_attempt_at").values_list("pk", flat=True)[:limit]],
        )
        self.stdout.write(json.dumps(result))
        if result["failed"]:
            raise CommandError("Há falhas de exclusão pendentes. As tarefas permanecem disponíveis para nova tentativa.")
