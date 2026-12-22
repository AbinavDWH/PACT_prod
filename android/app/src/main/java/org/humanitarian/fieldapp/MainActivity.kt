package org.humanitarian.fieldapp

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import org.humanitarian.fieldapp.ui.PactNavHost
import org.humanitarian.fieldapp.ui.PactTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent { PactTheme { PactNavHost() } }
    }
}
