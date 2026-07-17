package com.example.sora

import android.app.AppOpsManager
import android.app.usage.UsageEvents
import android.app.usage.UsageStatsManager
import android.content.Context
import android.content.Intent
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationManager
import android.os.Process
import android.provider.Settings
import android.webkit.JavascriptInterface
import androidx.core.app.ActivityCompat
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.PermissionController
import androidx.health.connect.client.permission.HealthPermission
import androidx.health.connect.client.records.ExerciseSessionRecord
import androidx.health.connect.client.records.RestingHeartRateRecord
import androidx.health.connect.client.records.SleepSessionRecord
import androidx.health.connect.client.records.StepsRecord
import androidx.health.connect.client.request.ReadRecordsRequest
import androidx.health.connect.client.time.TimeRangeFilter
import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.util.concurrent.TimeUnit

class SoraSignalsBridge(private val activity: MainActivity) {
    private val context: Context get() = activity.applicationContext

    @JavascriptInterface
    fun collectToday(): String {
        val zone = ZoneId.systemDefault()
        val start = LocalDate.now(zone).atStartOfDay(zone).toInstant().toEpochMilli()
        val end = System.currentTimeMillis()
        val result = JSONObject()
            .put("date", LocalDate.now(zone).toString())
            .put("collected_at", Instant.ofEpochMilli(end).toString())
            .put("device_timezone", zone.id)
            .put("usage_permission_granted", hasUsageAccess())
            .put("location_permission_granted", hasLocationPermission())

        if (hasUsageAccess()) collectUsage(start, end, result)
        collectHealth(start, end, result)
        lastLocation()?.let {
            result.put("location", JSONObject()
                .put("latitude", it.latitude)
                .put("longitude", it.longitude)
                .put("accuracy_m", it.accuracy.toDouble()))
        }
        return result.toString()
    }

    @JavascriptInterface
    fun openUsageAccessSettings() {
        activity.runOnUiThread {
            activity.startActivity(Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        }
    }

    @JavascriptInterface
    fun requestLocationPermission() {
        activity.runOnUiThread {
            ActivityCompat.requestPermissions(activity, arrayOf(
                android.Manifest.permission.ACCESS_FINE_LOCATION,
                android.Manifest.permission.ACCESS_COARSE_LOCATION,
            ), 4102)
        }
    }

    @JavascriptInterface
    fun requestHealthPermissions() {
        val permissions = setOf(
            HealthPermission.getReadPermission(StepsRecord::class),
            HealthPermission.getReadPermission(SleepSessionRecord::class),
            HealthPermission.getReadPermission(RestingHeartRateRecord::class),
            HealthPermission.getReadPermission(ExerciseSessionRecord::class),
        )
        activity.runOnUiThread {
            val contract = PermissionController.createRequestPermissionResultContract()
            activity.startActivity(contract.createIntent(activity, permissions))
        }
    }

    private fun hasUsageAccess(): Boolean {
        val ops = context.getSystemService(Context.APP_OPS_SERVICE) as AppOpsManager
        return ops.checkOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), context.packageName) == AppOpsManager.MODE_ALLOWED
    }

    private fun collectUsage(start: Long, end: Long, output: JSONObject) {
        val manager = context.getSystemService(Context.USAGE_STATS_SERVICE) as UsageStatsManager
        val screen = calculateScreen(manager, start, end)
        val durations = calculateExclusiveUsage(manager, start, end)
        val appUsage = JSONArray()
        durations.entries.sortedByDescending { it.value }.forEach { (packageName, millis) ->
            val descriptor = describeApp(packageName)
            val seconds = (millis / 1000L).toInt()
            appUsage.put(JSONObject()
                .put("package", packageName)
                .put("name", descriptor.first)
                .put("duration_seconds", seconds)
                .put("system", descriptor.second))
        }
        output.put("screen_time_minutes", (screen.first / 60000L).toInt())
        output.put("pickup_count", screen.second)
        output.put("app_usage", appUsage)
        output.put("raw_payload", JSONObject().put("usage_method", "event-exclusive-v2"))
    }

    private fun calculateScreen(manager: UsageStatsManager, start: Long, end: Long): Pair<Long, Int> {
        val events = manager.queryEvents(start - TimeUnit.DAYS.toMillis(1), end)
        val event = UsageEvents.Event()
        var interactiveStart: Long? = null
        var total = 0L
        var unlocks = 0
        while (events.hasNextEvent()) {
            events.getNextEvent(event)
            when (event.eventType) {
                UsageEvents.Event.SCREEN_INTERACTIVE -> interactiveStart = if (event.timeStamp < start) start else event.timeStamp
                UsageEvents.Event.SCREEN_NON_INTERACTIVE -> {
                    if (event.timeStamp >= start) interactiveStart?.let { total += (event.timeStamp - it).coerceAtLeast(0) }
                    interactiveStart = null
                }
                UsageEvents.Event.KEYGUARD_HIDDEN -> if (event.timeStamp >= start) unlocks++
            }
        }
        interactiveStart?.let { total += (end - it).coerceAtLeast(0) }
        return total to unlocks
    }

    private fun calculateExclusiveUsage(manager: UsageStatsManager, start: Long, end: Long): Map<String, Long> {
        val events = manager.queryEvents(start - TimeUnit.DAYS.toMillis(1), end)
        val event = UsageEvents.Event()
        val active = linkedMapOf<String, Pair<String, Long>>()
        val durations = linkedMapOf<String, Long>()
        var sequence = 0L
        var currentPackage: String? = null
        var screenInteractive = false
        var cursor = start
        fun accrue(until: Long) {
            val bounded = until.coerceIn(start, end)
            if (bounded > cursor && screenInteractive && currentPackage != null) {
                durations[currentPackage!!] = (durations[currentPackage!!] ?: 0L) + bounded - cursor
            }
            if (bounded > cursor) cursor = bounded
        }
        while (events.hasNextEvent()) {
            events.getNextEvent(event)
            if (event.timeStamp >= start) accrue(event.timeStamp)
            val key = "${event.packageName}/${event.className ?: "<unknown>"}"
            when (event.eventType) {
                UsageEvents.Event.SCREEN_INTERACTIVE -> screenInteractive = true
                UsageEvents.Event.SCREEN_NON_INTERACTIVE -> screenInteractive = false
                UsageEvents.Event.ACTIVITY_RESUMED -> {
                    val pkg = event.packageName ?: continue
                    sequence++
                    active.remove(key)
                    active[key] = pkg to sequence
                    currentPackage = pkg
                }
                UsageEvents.Event.ACTIVITY_PAUSED, UsageEvents.Event.ACTIVITY_STOPPED -> {
                    active.remove(key)
                    currentPackage = active.values.maxByOrNull { it.second }?.first
                }
            }
        }
        accrue(end)
        return durations.filterValues { it > 0 }
    }

    private fun describeApp(packageName: String): Pair<String, Boolean> = try {
        val info = context.packageManager.getApplicationInfo(packageName, 0)
        val label = context.packageManager.getApplicationLabel(info).toString().ifBlank { packageName }
        label to ((info.flags and ApplicationInfo.FLAG_SYSTEM) != 0)
    } catch (_: Exception) { packageName to false }

    private fun collectHealth(startMs: Long, endMs: Long, output: JSONObject) {
        val status = HealthConnectClient.getSdkStatus(context)
        output.put("health_connect_available", status == HealthConnectClient.SDK_AVAILABLE)
        if (status != HealthConnectClient.SDK_AVAILABLE) return
        try {
            runBlocking {
                val client = HealthConnectClient.getOrCreate(context)
                val requested = setOf(
                    HealthPermission.getReadPermission(StepsRecord::class),
                    HealthPermission.getReadPermission(SleepSessionRecord::class),
                    HealthPermission.getReadPermission(RestingHeartRateRecord::class),
                    HealthPermission.getReadPermission(ExerciseSessionRecord::class),
                )
                val granted = client.permissionController.getGrantedPermissions()
                output.put("health_permission_granted", granted.containsAll(requested))
                val filter = TimeRangeFilter.between(Instant.ofEpochMilli(startMs), Instant.ofEpochMilli(endMs))
                if (granted.contains(HealthPermission.getReadPermission(StepsRecord::class))) {
                    val records = client.readRecords(ReadRecordsRequest(StepsRecord::class, filter)).records
                    output.put("step_count", records.sumOf { it.count })
                }
                if (granted.contains(HealthPermission.getReadPermission(SleepSessionRecord::class))) {
                    val records = client.readRecords(ReadRecordsRequest(SleepSessionRecord::class, filter)).records
                    if (records.isNotEmpty()) output.put("sleep_minutes", records.sumOf { Duration.between(it.startTime, it.endTime).toMinutes() })
                }
                if (granted.contains(HealthPermission.getReadPermission(ExerciseSessionRecord::class))) {
                    val records = client.readRecords(ReadRecordsRequest(ExerciseSessionRecord::class, filter)).records
                    if (records.isNotEmpty()) output.put("active_minutes", records.sumOf { Duration.between(it.startTime, it.endTime).toMinutes() })
                }
                if (granted.contains(HealthPermission.getReadPermission(RestingHeartRateRecord::class))) {
                    val records = client.readRecords(ReadRecordsRequest(RestingHeartRateRecord::class, filter)).records
                    if (records.isNotEmpty()) output.put("resting_heart_rate", records.map { it.beatsPerMinute }.average())
                }
            }
        } catch (error: Exception) {
            output.put("health_error", error.javaClass.simpleName)
        }
    }

    private fun hasLocationPermission(): Boolean =
        ActivityCompat.checkSelfPermission(context, android.Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED ||
            ActivityCompat.checkSelfPermission(context, android.Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED

    private fun lastLocation(): Location? {
        if (!hasLocationPermission()) return null
        val manager = context.getSystemService(Context.LOCATION_SERVICE) as LocationManager
        return manager.getProviders(true).mapNotNull { provider ->
            try { manager.getLastKnownLocation(provider) } catch (_: SecurityException) { null }
        }.maxByOrNull { it.time }
    }
}
