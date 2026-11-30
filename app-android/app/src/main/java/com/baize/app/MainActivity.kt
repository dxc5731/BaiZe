package com.baize.app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import com.baize.app.navigation.AppNavigation
import com.baize.app.ui.theme.BaiZeTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            BaiZeTheme {
                AppNavigation()
            }
        }
    }
}
