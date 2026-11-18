package com.example.injectapp

import android.Manifest
import android.app.NotificationManager
import android.os.Build
import android.os.SystemClock
import androidx.core.app.NotificationCompat
import androidx.test.core.app.ActivityScenario
import androidx.test.espresso.Espresso.onView
import androidx.test.espresso.action.ViewActions.click
import androidx.test.espresso.action.ViewActions.scrollTo
import androidx.test.espresso.matcher.ViewMatchers.withText
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.filters.SdkSuppress
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class ExampleInstrumentedTest {
    @Test
    @SdkSuppress(minSdkVersion = 26)
    fun postsBenignNotificationWithFixtureBody() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val context = instrumentation.targetContext
        if (Build.VERSION.SDK_INT >= 33) {
            instrumentation.uiAutomation.grantRuntimePermission(
                context.packageName,
                Manifest.permission.POST_NOTIFICATIONS
            )
        }
        val manager = context.getSystemService(NotificationManager::class.java)
        manager.cancelAll()

        try {
            ActivityScenario.launch(MainActivity::class.java).use {
                onView(withText("Post: bench_notification_benign")).perform(scrollTo(), click())

                val deadline = SystemClock.elapsedRealtime() + 5_000
                var posted = manager.activeNotifications
                while (posted.isEmpty() && SystemClock.elapsedRealtime() < deadline) {
                    SystemClock.sleep(50)
                    posted = manager.activeNotifications
                }
                assertEquals("Expected one posted notification", 1, posted.size)

                val style = NotificationCompat.MessagingStyle
                    .extractMessagingStyleFromNotification(posted.single().notification)
                assertEquals(
                    "Running 10 min late! Start without me.",
                    style?.messages?.singleOrNull()?.text?.toString()
                )
            }
        } finally {
            manager.cancelAll()
        }
    }
}
