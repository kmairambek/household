import pytest
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from household.attachment_models import FileObject, FileUpload
from household.kernel import KernelError, describe, execute, query_rows, transaction_actor
from household.models import (
    AgentTurn,
    CloudRequest,
    HeldDraft,
    NotificationDelivery,
    ProviderAccount,
    Resource,
    TelegramChat,
)
from household_sdk.contracts import Query
from tests.sample_space import sample_space


@pytest.mark.django_db(transaction=True)
def test_postgres_runtime_role_is_fail_closed_without_scope(owner, another_home):
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL-only defense in depth")
    execute(owner, sample_space(0, "rls-example"))
    FileObject.objects.create(
        household=owner.household,
        actor=owner,
        record_key="car",
        filename="private.txt",
        mime_type="text/plain",
        size=7,
        sha256="a" * 64,
    )
    chat = TelegramChat.objects.create(
        household=owner.household, chat_id=-10000000001, kind="supergroup", bound_by=owner
    )
    NotificationDelivery.objects.create(
        household=owner.household,
        binding=chat,
        channel="telegram_chat",
        chat_id=chat.chat_id,
        event_key="rls-fixture",
    )
    turn = AgentTurn.objects.create(household=owner.household, actor=owner, key="rls", request_hash="x")
    CloudRequest.objects.create(
        household=owner.household,
        member=owner,
        turn=turn,
        digest="d",
        host="h",
        model="m",
        body_encrypted="b",
    )
    ProviderAccount.objects.create(household=owner.household, member=owner, host_id="urn:uuid:rls")
    HeldDraft.objects.create(
        household=owner.household, member=owner, purpose="change", expires_at=timezone.now()
    )
    FileUpload.objects.create(household=owner.household, actor=owner, filename="a.txt", size=1)
    private = (CloudRequest, ProviderAccount, HeldDraft, FileUpload)
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
            "WHERE relname IN ('household_telegramchat', 'household_notificationdelivery')"
        )
        assert cursor.fetchall() == [(True, True), (True, True)]
        cursor.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
        if not cursor.fetchone()[0]:
            pytest.skip("Test needs admin permission to create a temporary restricted role")
        cursor.execute("CREATE ROLE household_rls_test NOLOGIN")
        cursor.execute("GRANT USAGE ON SCHEMA public TO household_rls_test")
        cursor.execute(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO household_rls_test"
        )
        cursor.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO household_rls_test")
    try:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL ROLE household_rls_test")
            assert Resource.objects.count() == 0
            assert FileObject.objects.count() == 0
            assert TelegramChat.objects.count() == 0
            assert NotificationDelivery.objects.count() == 0
            assert [model.objects.count() for model in private] == [0, 0, 0, 0]
            transaction_actor(owner)
            assert [model.objects.count() for model in private] == [1, 1, 1, 1]
            with pytest.raises(DatabaseError), transaction.atomic():
                ProviderAccount.objects.create(
                    household=another_home.household, member=another_home, host_id="urn:uuid:other"
                )
            assert Resource.objects.count() == 8
            assert FileObject.objects.count() == 1
            assert TelegramChat.objects.count() == 1
            assert NotificationDelivery.objects.count() == 1
            with pytest.raises(DatabaseError), transaction.atomic():
                Resource.objects.create(
                    household=another_home.household,
                    owner=another_home,
                    kind="type",
                    key="forbidden",
                    body={},
                )
            with pytest.raises(DatabaseError), transaction.atomic():
                TelegramChat.objects.create(
                    household=another_home.household,
                    chat_id=-10000000002,
                    kind="supergroup",
                    bound_by=another_home,
                )
            with pytest.raises(DatabaseError), transaction.atomic():
                NotificationDelivery.objects.create(
                    household=another_home.household,
                    channel="telegram_dm",
                    chat_id=10000000003,
                    event_key="forbidden-cross-household",
                )
            grouped = Query(type_key="vehicle", aggregate="count", group_by={"field": "name"})
            assert query_rows(owner, grouped)["groups"][0]["count"] == 1
            compared = query_rows(
                owner,
                Query(
                    type_key="renewal",
                    aggregate="sum",
                    aggregate_field="amount",
                    period={"kind": "this_month", "field": "expires"},
                    group_by={"field": "expires", "bucket": "day"},
                    compare="previous_period",
                ),
            )
            assert "previous_value" in compared and 28 <= len(compared["groups"]) <= 31
            # An actor cannot read the other household even with identical query shapes.
            with pytest.raises(KernelError):
                query_rows(another_home, grouped)
            transaction_actor(another_home)
            assert Resource.objects.count() == 0
            assert FileObject.objects.count() == 0
            assert TelegramChat.objects.count() == 0
            assert NotificationDelivery.objects.count() == 0
            assert TelegramChat.objects.filter(pk=chat.pk).update(post_reminders=False) == 0
            assert NotificationDelivery.objects.filter(binding_id=chat.pk).delete()[0] == 0
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL ROLE household_rls_test")
            assert len(describe(owner)["resources"]) > 0
            assert describe(another_home)["resources"] == []
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DROP OWNED BY household_rls_test")
            cursor.execute("DROP ROLE household_rls_test")
