# BaiZe Watch Mode wiring v1
set(SOURCES
    "audio/audio_codec.cc"
    "audio/audio_service.cc"
    "audio/codecs/es8311_audio_codec.cc"
    "audio/processors/audio_debugger.cc"
    "led/single_led.cc"
    "led/circular_strip.cc"
    "led/gpio_led.cc"
    "display/display.cc"
    "display/lcd_display.cc"
    "display/baize_ui.cc"
    "display/baize_watch_ui.cc"
    "display/baize_screen_mirror.cc"
    "assets/baize_pixel_assets.cc"
    "assets/baize_sdcard.cc"
    "protocols/protocol.cc"
    "protocols/mqtt_protocol.cc"
    "protocols/websocket_protocol.cc"
    "vision/baize_vision.cc"
    "sensors/baize_sensors.cc"
    "mcp_server.cc"
    "system_info.cc"
    "application.cc"
    "application_demo.cc"
    "ota.cc"
    "settings.cc"
    "device_state_event.cc"
    "main.cc"
)

set(INCLUDE_DIRS "." "display" "audio" "protocols" "vision" "sensors" "assets")

file(GLOB BOARD_COMMON_SOURCES ${CMAKE_CURRENT_SOURCE_DIR}/boards/common/*.cc)
list(APPEND SOURCES ${BOARD_COMMON_SOURCES})
list(APPEND INCLUDE_DIRS ${CMAKE_CURRENT_SOURCE_DIR}/boards/common)

set(BOARD_TYPE "HiwonderExploit_S3")
file(GLOB BOARD_SOURCES
    ${CMAKE_CURRENT_SOURCE_DIR}/boards/${BOARD_TYPE}/*.cc
    ${CMAKE_CURRENT_SOURCE_DIR}/boards/${BOARD_TYPE}/*.c
)
list(APPEND SOURCES ${BOARD_SOURCES})
list(APPEND INCLUDE_DIRS ${CMAKE_CURRENT_SOURCE_DIR}/boards/${BOARD_TYPE})

if(CONFIG_USE_AUDIO_PROCESSOR)
    list(APPEND SOURCES "audio/processors/afe_audio_processor.cc")
else()
    list(APPEND SOURCES "audio/processors/no_audio_processor.cc")
endif()

if(CONFIG_USE_AFE_WAKE_WORD)
    list(APPEND SOURCES "audio/wake_words/afe_wake_word.cc")
elseif(CONFIG_USE_ESP_WAKE_WORD)
    list(APPEND SOURCES "audio/wake_words/esp_wake_word.cc")
elseif(CONFIG_USE_CUSTOM_WAKE_WORD)
    list(APPEND SOURCES "audio/wake_words/custom_wake_word.cc")
endif()

if(CONFIG_LANGUAGE_EN_US)
    set(LANG_DIR "en-US")
else()
    set(LANG_DIR "zh-CN")
endif()

set(LANG_JSON "${CMAKE_CURRENT_SOURCE_DIR}/assets/locales/${LANG_DIR}/language.json")
set(LANG_HEADER "${CMAKE_CURRENT_SOURCE_DIR}/assets/lang_config.h")
file(GLOB LANG_SOUNDS ${CMAKE_CURRENT_SOURCE_DIR}/assets/locales/${LANG_DIR}/*.ogg)
file(GLOB COMMON_SOUNDS ${CMAKE_CURRENT_SOURCE_DIR}/assets/common/*.ogg)

list(APPEND SOURCES
    "watch_mode/baize_watch_mode.cc"
    "watch_mode/watch_intervention.cc"
    "watch_mode/watch_perf.cc"
    "watch_mode/watch_application.cc"
    "watch_mode/watch_painter.cc"
    "watch_mode/watch_swipe.cc"
    "watch_mode/watch_faces.cc"
    "watch_mode/watch_stars.cc"
    "watch_mode/watch_orb_physics.cc"
    "watch_mode/watch_todo_ui.cc"
    "watch_mode/watch_dialog_ui.cc"
)

idf_component_register(
    SRCS ${SOURCES}
    EMBED_FILES ${LANG_SOUNDS} ${COMMON_SOUNDS}
        "watch_mode/generated/baize_watch_pack.bin"
        "watch_mode/generated/baize_watch_glyphs.bin"
    INCLUDE_DIRS ${INCLUDE_DIRS}
    WHOLE_ARCHIVE
)

if(NOT BOARD_NAME)
    set(BOARD_NAME "BaiZe_Hiwonder_S3")
endif()
target_compile_definitions(${COMPONENT_LIB}
    PRIVATE BOARD_TYPE=\"${BOARD_TYPE}\" BOARD_NAME=\"${BOARD_NAME}\"
)

# High-FPS (-O3) compiler optimization on graphics, display, mirror, and watch-mode hot paths
# while keeping global Wi-Fi/mbedtls/Opus -Os so baize_l1_firmware.bin fits comfortably in ota_0 (6MB).
set_source_files_properties(
    "display/lcd_display.cc"
    "display/baize_ui.cc"
    "display/baize_screen_mirror.cc"
    "watch_mode/baize_watch_mode.cc"
    "watch_mode/watch_perf.cc"
    "watch_mode/watch_painter.cc"
    "watch_mode/watch_swipe.cc"
    "watch_mode/watch_faces.cc"
    "watch_mode/watch_stars.cc"
    "watch_mode/watch_orb_physics.cc"
    "watch_mode/watch_todo_ui.cc"
    "watch_mode/watch_dialog_ui.cc"
    PROPERTIES COMPILE_OPTIONS "-O3"
)

add_custom_command(
    OUTPUT ${LANG_HEADER}
    COMMAND ${python} ${PROJECT_DIR}/scripts/gen_lang.py
            --language "${LANG_DIR}"
            --output "${LANG_HEADER}"
    DEPENDS
        ${LANG_JSON}
        ${PROJECT_DIR}/scripts/gen_lang.py
    COMMENT "Generating ${LANG_DIR} language config"
)

add_custom_target(lang_header ALL
    DEPENDS ${LANG_HEADER}
)
