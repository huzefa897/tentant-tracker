"""A tenancy's electricity meter readings: list and record, void and correct
(billing/meter.py). Reached through the property and tenancy (ScopedLookupMixin), so another
property's readings 404."""

from rest_framework import exceptions, status, viewsets
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response

from properties.roles import Capability, role_can

from .meter import (
    DuplicateReadingDayError,
    InvalidReadingError,
    MeterNotSetUpError,
    NothingToCorrectReadingError,
    ReadingFeedsUnitsError,
    ReadingIdempotencyConflictError,
    ReadingInUseError,
    ReadingNotAllowedError,
    ReadingNotFoundError,
    ReadingVoidConflictError,
    ReadingVoidError,
    baseline,
    correct_meter_reading,
    last_billed,
    latest_reading,
    meter_readings_with_consumption,
    record_meter_reading,
    void_meter_reading,
)
from .models import MeterReading, RentEntry
from .serializers import (
    MeterReadingCorrectionSerializer,
    MeterReadingCreateSerializer,
    MeterReadingVoidSerializer,
    format_month,
    meter_point,
    meter_reading_data,
)
from .views import IdempotencyConflict, ScopedLookupMixin, idempotency_key

READINGS_FORBIDDEN = "Your role can't record meter readings."


class Conflict(exceptions.APIException):
    status_code = status.HTTP_409_CONFLICT

    def __init__(self, code: str, detail: str, **extra):
        super().__init__({"code": code, "detail": detail, **extra})


def meter_not_set_up() -> exceptions.ValidationError:
    return exceptions.ValidationError(
        {"reading": ["This tenancy's meter isn't set up: an owner sets its baseline in admin."]}
    )


def invalid_reading(error: InvalidReadingError) -> exceptions.ValidationError:
    return exceptions.ValidationError({error.field: [error.detail]})


def duplicate_day() -> Conflict:
    return Conflict("duplicate_reading_day", "This tenancy already has a reading on that day.")


def reading_in_use(error: ReadingInUseError) -> Conflict:
    return Conflict(
        "reading_in_use",
        "Bills are measured from this reading: void them first, newest first.",
        entries=[
            {"id": str(entry.pk), "billingMonth": format_month(entry.billing_month)}
            for entry in error.entries
        ],
    )


def reading_feeds_units(error: ReadingFeedsUnitsError) -> Conflict:
    return Conflict(
        "reading_feeds_units",
        "Readings entered as units were worked out from this one: void them first, newest first.",
        readings=[
            {
                "id": str(reading.pk),
                "reading": f"{reading.reading:.3f}",
                "readOn": reading.read_on.isoformat(),
            }
            for reading in error.readings
        ],
    )


def readings_response(tenancy) -> dict:
    """{baseline, lastBilled, readings}: the meter's start, where the next meter bill starts,
    and every reading newest first (void ones too, marked), with its consumption."""
    billed_by = {
        reading_id: {"id": str(entry_id), "billingMonth": format_month(month)}
        for reading_id, entry_id, month in RentEntry.objects.active()
        .filter(tenancy=tenancy, closing_reading__isnull=False)
        .values_list("closing_reading_id", "pk", "billing_month")
    }
    start = baseline(tenancy)
    last = last_billed(tenancy)
    return {
        "baseline": None if start is None else meter_point(start.reading, start.read_on, False),
        "lastBilled": None
        if last is None
        else meter_point(last.reading, last.read_on, last.reading_id),
        "readings": [
            meter_reading_data(reading, consumption, billed_by.get(reading.pk))
            for reading, consumption in meter_readings_with_consumption(tenancy)
        ],
    }


class MeterReadingViewSet(ScopedLookupMixin, viewsets.GenericViewSet):
    """GET: the tenancy's meter (readings_response), unpaginated (a reading a month or so).
    POST {reading, readOn, notes?} with an Idempotency-Key header records one (owners and
    managers): 201 with the meter, 200 for a retry, 400 when it doesn't fit the others (the
    field says why) or the meter isn't set up, 409 duplicate_reading_day."""

    pagination_class = None

    def list(self, request, *args, **kwargs):
        return Response(readings_response(self.get_tenancy()))

    def latest(self, request, *args, **kwargs):
        """GET .../meter-readings/latest/: {latest: {reading, readOn, id, fromUnits} | null},
        what the meter last said (meter.latest_reading: the newest active reading, else the
        baseline, its id null), without the whole history; null without a meter."""
        point = latest_reading(self.get_tenancy())
        if point is None:
            return Response({"latest": None})
        return Response(
            {
                "latest": meter_point(
                    point.reading, point.read_on, point.reading_id, point.from_units
                )
            }
        )

    def create(self, request, *args, **kwargs):
        tenancy = self.get_tenancy()
        if not role_can(self.get_property().role, Capability.RECORD_READINGS):
            raise exceptions.PermissionDenied(READINGS_FORBIDDEN)
        serializer = MeterReadingCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        key = idempotency_key(request, required=True)
        try:
            result = record_meter_reading(
                tenancy_id=tenancy.pk,
                actor=request.user,
                validated_data=serializer.validated_data,
                idempotency_key=key,
            )
        except ReadingNotFoundError:
            raise exceptions.NotFound() from None
        except ReadingNotAllowedError:
            raise exceptions.PermissionDenied(READINGS_FORBIDDEN) from None
        except MeterNotSetUpError:
            raise meter_not_set_up() from None
        except InvalidReadingError as error:
            raise invalid_reading(error) from None
        except DuplicateReadingDayError:
            raise duplicate_day() from None
        except ReadingIdempotencyConflictError:
            raise IdempotencyConflict() from None

        tenancy.refresh_from_db()
        return Response(
            {"reading": str(result.reading.pk), "meter": readings_response(tenancy)},
            status=status.HTTP_201_CREATED if result.created else status.HTTP_200_OK,
        )


class ReadingLookupMixin(ScopedLookupMixin):
    def get_reading(self):
        return get_object_or_404(
            MeterReading.objects.filter(tenancy=self.get_tenancy()), pk=self.kwargs["reading_id"]
        )

    def check_role(self):
        if not role_can(self.get_property().role, Capability.RECORD_READINGS):
            raise exceptions.PermissionDenied(READINGS_FORBIDDEN)


class MeterReadingVoidViewSet(ReadingLookupMixin, viewsets.GenericViewSet):
    """POST {reason}: voids a reading recorded by mistake (201 with the meter; 200 for a retry
    with the same reason). 409 reading_in_use (with every bill to void first, newest first),
    reading_feeds_units (with the units-entered readings to void first, newest first),
    reading_void_conflict."""

    pagination_class = None

    def create(self, request, *args, **kwargs):
        reading = self.get_reading()
        self.check_role()
        serializer = MeterReadingVoidSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            result = void_meter_reading(
                tenancy_id=reading.tenancy_id,
                reading_id=reading.pk,
                actor=request.user,
                reason=serializer.validated_data["reason"],
            )
        except ReadingNotFoundError:
            raise exceptions.NotFound() from None
        except ReadingNotAllowedError:
            raise exceptions.PermissionDenied(READINGS_FORBIDDEN) from None
        except ReadingInUseError as error:
            raise reading_in_use(error) from None
        except ReadingFeedsUnitsError as error:
            raise reading_feeds_units(error) from None
        except ReadingVoidConflictError:
            raise Conflict(
                "reading_void_conflict", "This reading was already voided with another reason."
            ) from None
        return Response(
            {"reading": str(result.reading.pk), "meter": readings_response(self.get_tenancy())},
            status=status.HTTP_201_CREATED if result.created else status.HTTP_200_OK,
        )


class MeterReadingCorrectionViewSet(ReadingLookupMixin, viewsets.GenericViewSet):
    """POST {reason, reading, readOn, notes?} with an Idempotency-Key header: voids the reading
    and records its replacement together (201 with the replacement's id and the meter; 200 for
    a retry). 400 when the replacement doesn't fit the other readings or changes nothing; 409
    reading_in_use, reading_feeds_units, reading_void, duplicate_reading_day, idempotency_conflict."""

    pagination_class = None

    def create(self, request, *args, **kwargs):
        reading = self.get_reading()
        self.check_role()
        serializer = MeterReadingCorrectionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        key = idempotency_key(request, required=True)
        data = dict(serializer.validated_data)
        reason = data.pop("reason")
        try:
            result = correct_meter_reading(
                tenancy_id=reading.tenancy_id,
                reading_id=reading.pk,
                actor=request.user,
                reason=reason,
                validated_data=data,
                idempotency_key=key,
            )
        except ReadingNotFoundError:
            raise exceptions.NotFound() from None
        except ReadingNotAllowedError:
            raise exceptions.PermissionDenied(READINGS_FORBIDDEN) from None
        except ReadingInUseError as error:
            raise reading_in_use(error) from None
        except ReadingFeedsUnitsError as error:
            raise reading_feeds_units(error) from None
        except ReadingVoidError:
            raise Conflict("reading_void", "This reading is void: it can't be corrected.") from None
        except NothingToCorrectReadingError:
            raise exceptions.ValidationError(
                {"nonFieldErrors": ["Change the reading, its date or the notes."]}
            ) from None
        except MeterNotSetUpError:
            raise meter_not_set_up() from None
        except InvalidReadingError as error:
            raise invalid_reading(error) from None
        except DuplicateReadingDayError:
            raise duplicate_day() from None
        except ReadingIdempotencyConflictError:
            raise IdempotencyConflict() from None
        return Response(
            {
                "reading": str(result.replacement.pk),
                "meter": readings_response(self.get_tenancy()),
            },
            status=status.HTTP_201_CREATED if result.created else status.HTTP_200_OK,
        )
