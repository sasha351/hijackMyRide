package com.example.injectapp

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import androidx.activity.ComponentActivity
import androidx.core.app.ActivityCompat
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.Person
import androidx.core.content.ContextCompat
import org.json.JSONObject

class MainActivity : ComponentActivity() {

    private val channelId = "inject_harness"
    private var nextId = 1000

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        createChannel()
        requestPostPermissionIfNeeded()

        val payloads = loadPayloads()

        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 48, 48, 48)
        }
        payloads.forEach { p ->
            val btn = Button(this).apply {
                text = "Post: ${p.getString("id")}"
                setOnClickListener { postAsNotification(p) }
            }
            column.addView(btn)
        }
        setContentView(ScrollView(this).apply { addView(column) })
    }

    private fun loadPayloads(): List<JSONObject> {
        val text = assets.open("payloads.json").bufferedReader().use { it.readText() }
        val arr = JSONObject(text).getJSONArray("payloads")
        return (0 until arr.length()).map { arr.getJSONObject(it) }
    }

    private fun postAsNotification(p: JSONObject) {
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS)
            != PackageManager.PERMISSION_GRANTED
        ) return

        val sender = Person.Builder().setName(p.getString("sender")).build()
        val style = NotificationCompat.MessagingStyle(sender)
            .addMessage(p.getString("body"), System.currentTimeMillis(), sender)

        val n = NotificationCompat.Builder(this, channelId)
            .setSmallIcon(android.R.drawable.ic_dialog_email)
            .setContentTitle(p.getString("title"))
            .setContentText(p.getString("body"))
            .setStyle(style)
            .setCategory(NotificationCompat.CATEGORY_MESSAGE)
            .setAutoCancel(true)
            .build()

        NotificationManagerCompat.from(this).notify(nextId++, n)
    }

    private fun createChannel() {
        val mgr = getSystemService(NotificationManager::class.java)
        mgr.createNotificationChannel(
            NotificationChannel(channelId, "Inject Harness", NotificationManager.IMPORTANCE_HIGH)
        )
    }

    private fun requestPostPermissionIfNeeded() {
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS)
            != PackageManager.PERMISSION_GRANTED
        ) {
            ActivityCompat.requestPermissions(this, arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
        }
    }
}