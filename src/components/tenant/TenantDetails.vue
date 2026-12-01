<script setup lang="ts">
import { computed } from 'vue'
import { PhClockCounterClockwise, PhGauge, PhPlus, PhUser } from '@phosphor-icons/vue'

import LoadingRegion from '@/components/common/LoadingRegion.vue'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import type { MeterPoint } from '@/types/meterReading'
import type { Tenant } from '@/types/tenant'
import { formatINR } from '@/utils/currency'
import { formatDateValue, formatOrdinal } from '@/utils/date'
import { formatReading, FROM_UNITS_REPORTED } from '@/utils/electricity'
import { formatIndianPhoneNumberNational } from '@/utils/phone'

const props = defineProps<{
  tenant: Tenant
  // Saved bills for this tenant; null while unknown (not loaded, or loading failed).
  entryCount?: number | null
  // The meter's newest reading (or the starting one, before any), and how loading the meter
  // went: null while it loads, after a failure, or when the loaded meter has none. Only for a
  // tenant with a meter.
  latestReading?: MeterPoint | null
  meterStatus?: 'loading' | 'ready' | 'error'
}>()

const emit = defineEmits<{
  addEntry: []
  viewEntries: []
  viewMeter: []
}>()

// The tenancy's terms as one quiet list; the name and flat are the heading, never repeated.
// The mobile number is a tel: link, so it rings from a phone.
const details = computed(() => [
  { label: 'Rent', value: formatINR(props.tenant.rentAmount) },
  { label: 'Due each month', value: formatOrdinal(props.tenant.rentDueDay) },
  { label: 'Electricity', value: `${formatINR(props.tenant.electricityRate)} / unit` },
  { label: 'Deposit', value: formatINR(props.tenant.depositAmount) },
])

const mobile = computed(() => ({
  value: formatIndianPhoneNumberNational(props.tenant.mobileNumber),
  href: `tel:${props.tenant.mobileNumber}`,
}))

// The meter's latest reading, never the starting one once there are readings. A failed load
// says so rather than falling back to an older figure.
const NOT_SET_UP = {
  state: 'off' as const,
  value: 'Not set up',
  title: 'Set its starting reading in admin',
}

const meter = computed(() => {
  if (!props.tenant.meterBaseline) return NOT_SET_UP
  if (props.latestReading) {
    return {
      state: 'ready' as const,
      value: formatReading(props.latestReading.reading),
      note:
        `Latest reading, ${formatDateValue(props.latestReading.readOn)}` +
        (props.latestReading.fromUnits ? `, ${FROM_UNITS_REPORTED}` : ''),
    }
  }
  if (props.meterStatus === 'error') return { state: 'error' as const, value: 'Couldn’t load' }
  // Loaded, with no reading to show: the meter was turned off since the tenant was loaded.
  if (props.meterStatus === 'ready') return NOT_SET_UP
  return { state: 'loading' as const }
})
</script>

<template>
  <section aria-labelledby="tenant-name">
    <div class="rounded-xl border bg-card p-4 sm:p-6">
      <div class="flex items-center gap-4">
        <div
          class="flex size-12 shrink-0 items-center justify-center rounded-full bg-secondary text-primary"
          aria-hidden="true"
        >
          <PhUser class="size-6" />
        </div>
        <div class="min-w-0">
          <h2 id="tenant-name" class="truncate text-xl font-semibold sm:text-2xl">
            {{ tenant.name }}
          </h2>
          <p class="text-muted-foreground">Flat {{ tenant.flatNumber }}</p>
        </div>
      </div>

      <!-- Below the name: the page fills it (the dashboard shows the latest bill). -->
      <div v-if="$slots['latest-entry']" class="mt-5">
        <slot name="latest-entry" />
      </div>

      <dl class="mt-5 grid grid-cols-2 gap-x-6 gap-y-4 border-t pt-5 sm:grid-cols-3 lg:grid-cols-6">
        <div v-for="item in details" :key="item.label" class="min-w-0">
          <dt class="text-sm text-muted-foreground">{{ item.label }}</dt>
          <dd class="mt-0.5 truncate font-semibold tabular-nums">{{ item.value }}</dd>
        </div>
        <div class="min-w-0" data-testid="tenant-meter">
          <dt class="text-sm text-muted-foreground">Meter</dt>
          <dd v-if="meter.state === 'loading'" class="mt-1.5">
            <LoadingRegion label="Loading the latest reading…">
              <Skeleton class="h-4 w-16" />
            </LoadingRegion>
          </dd>
          <dd
            v-else-if="meter.state === 'error'"
            class="mt-0.5 truncate text-muted-foreground"
            role="alert"
          >
            {{ meter.value }}
          </dd>
          <dd
            v-else
            class="mt-0.5 truncate font-semibold tabular-nums"
            :title="meter.state === 'off' ? meter.title : undefined"
          >
            {{ meter.value }}
            <span
              v-if="meter.state === 'ready'"
              class="block truncate text-sm font-normal text-muted-foreground"
              >{{ meter.note }}</span
            >
          </dd>
        </div>
        <div class="min-w-0">
          <dt class="text-sm text-muted-foreground">Mobile</dt>
          <dd class="mt-0.5 truncate font-semibold tabular-nums">
            <a
              :href="mobile.href"
              class="rounded-sm underline-offset-4 outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/50"
              >{{ mobile.value }}</a
            >
          </dd>
        </div>
      </dl>

      <div class="mt-6 flex flex-col gap-3 sm:flex-row">
        <Button class="h-11 px-6" @click="emit('addEntry')">
          <PhPlus aria-hidden="true" />
          New bill
        </Button>
        <Button variant="outline" class="h-11 px-6" @click="emit('viewEntries')">
          <PhClockCounterClockwise aria-hidden="true" />
          Bills<template v-if="entryCount != null"> ({{ entryCount }})</template>
        </Button>
        <Button
          v-if="tenant.meterBaseline"
          variant="outline"
          class="h-11 px-6"
          @click="emit('viewMeter')"
        >
          <PhGauge aria-hidden="true" />
          Meter readings
        </Button>
      </div>
    </div>
  </section>
</template>
