#include "websocket_protocol.h"
#include "board.h"
#include "system_info.h"
#include "application.h"
#include "settings.h"

#include <cstring>
#include <cJSON.h>
#include <esp_log.h>
#include <arpa/inet.h>
#include "assets/lang_config.h"

#define TAG "WS"

WebsocketProtocol::WebsocketProtocol() {
    event_group_handle_ = xEventGroupCreate();
}

WebsocketProtocol::~WebsocketProtocol() {
    vEventGroupDelete(event_group_handle_);
}

bool WebsocketProtocol::Start() {
    return OpenAudioChannel();
}

bool WebsocketProtocol::SendAudio(std::unique_ptr<AudioStreamPacket> packet) {
    if (websocket_ == nullptr || !websocket_->IsConnected()) {
        return false;
    }

    if (version_ == 2) {
        std::string serialized;
        serialized.resize(sizeof(BinaryProtocol2) + packet->payload.size());
        auto bp2 = reinterpret_cast<BinaryProtocol2*>(serialized.data());
        bp2->version = htons(static_cast<uint16_t>(version_));
        bp2->type = htons(0); // 0 = OPUS audio frame
        bp2->reserved = htonl(0);
        bp2->timestamp = htonl(packet->timestamp);
        bp2->payload_size = htonl(static_cast<uint32_t>(packet->payload.size()));
        memcpy(bp2->payload, packet->payload.data(), packet->payload.size());

        return websocket_->Send(serialized.data(), serialized.size(), true);
    } else if (version_ == 3) {
        std::string serialized;
        serialized.resize(sizeof(BinaryProtocol3) + packet->payload.size());
        auto bp3 = reinterpret_cast<BinaryProtocol3*>(serialized.data());
        bp3->type = 0;
        bp3->reserved = 0;
        bp3->payload_size = htons(static_cast<uint16_t>(packet->payload.size()));
        memcpy(bp3->payload, packet->payload.data(), packet->payload.size());

        return websocket_->Send(serialized.data(), serialized.size(), true);
    } else {
        return websocket_->Send(packet->payload.data(), packet->payload.size(), true);
    }
}

bool WebsocketProtocol::SendVisionChunk(uint16_t frame_id, uint8_t chunk_idx, uint8_t anchor_code,
                                        uint32_t timestamp_ms, const uint8_t* data, size_t len) {
    if (websocket_ == nullptr || !websocket_->IsConnected() || data == nullptr || len == 0) {
        return false;
    }
    if (sizeof(BinaryProtocol2) + len > 65000) {
        ESP_LOGE(TAG, "Vision chunk exceeds WS frame limit: %u", (unsigned)len);
        return false;
    }

    std::string serialized;
    serialized.resize(sizeof(BinaryProtocol2) + len);
    auto bp2 = reinterpret_cast<BinaryProtocol2*>(serialized.data());
    uint32_t packed_res = (static_cast<uint32_t>(frame_id) << 16) |
                          (static_cast<uint32_t>(chunk_idx) << 8) |
                          static_cast<uint32_t>(anchor_code);
    bp2->version = htons(2);
    bp2->type = htons(2); // 2 = JPEG / BaiZe vision chunk
    bp2->reserved = htonl(packed_res);
    bp2->timestamp = htonl(timestamp_ms);
    bp2->payload_size = htonl(static_cast<uint32_t>(len));
    memcpy(bp2->payload, data, len);

    return websocket_->Send(serialized.data(), serialized.size(), true);
}

bool WebsocketProtocol::SendText(const std::string& text) {
    if (websocket_ == nullptr || !websocket_->IsConnected()) {
        return false;
    }

    if (!websocket_->Send(text)) {
        ESP_LOGE(TAG, "Failed to send text: %s", text.c_str());
        error_occurred_ = true;
        return false;
    }

    return true;
}

bool WebsocketProtocol::IsAudioChannelOpened() const {
    return websocket_ != nullptr && websocket_->IsConnected() && !error_occurred_ && !IsTimeout();
}

void WebsocketProtocol::CloseAudioChannel() {
    websocket_.reset();
}

bool WebsocketProtocol::OpenAudioChannel() {
    Settings settings("websocket", false);
    std::string url = settings.GetString("url", CONFIG_BAIZE_WS_URL);
    if (url.empty()) {
        url = CONFIG_BAIZE_WS_URL;
    }
    std::string token = settings.GetString("token", CONFIG_BAIZE_WS_TOKEN);
    int version = settings.GetInt("version", 2);
    if (version != 0) {
        version_ = version;
    }

    error_occurred_ = false;
    xEventGroupClearBits(event_group_handle_, WEBSOCKET_PROTOCOL_SERVER_HELLO_EVENT);

    auto network = Board::GetInstance().GetNetwork();
    websocket_ = network->CreateWebSocket(1);
    if (websocket_ == nullptr) {
        ESP_LOGE(TAG, "Failed to create websocket");
        return false;
    }

    if (!token.empty()) {
        if (token.find(" ") == std::string::npos) {
            token = "Bearer " + token;
        }
        websocket_->SetHeader("Authorization", token.c_str());
    }
    websocket_->SetHeader("Protocol-Version", std::to_string(version_).c_str());
    websocket_->SetHeader("Device-Id", SystemInfo::GetMacAddress().c_str());
    websocket_->SetHeader("Client-Id", Board::GetInstance().GetUuid().c_str());

    websocket_->OnData([this](const char* data, size_t len, bool binary) {
        last_incoming_time_ = std::chrono::steady_clock::now();
        if (binary) {
            if (on_incoming_audio_ != nullptr) {
                if (version_ == 2) {
                    if (len < sizeof(BinaryProtocol2)) {
                        ESP_LOGW(TAG, "Dropped short BinaryProtocol2 frame: len=%u", (unsigned)len);
                        return;
                    }
                    const auto* bp2 = reinterpret_cast<const BinaryProtocol2*>(data);
                    uint16_t bp_type = ntohs(bp2->type);
                    uint32_t bp_ts = ntohl(bp2->timestamp);
                    uint32_t bp_size = ntohl(bp2->payload_size);
                    if (sizeof(BinaryProtocol2) + bp_size > len) {
                        ESP_LOGW(TAG, "Invalid BinaryProtocol2 payload_size=%lu len=%u",
                                 (unsigned long)bp_size, (unsigned)len);
                        return;
                    }
                    if (bp_type == 0) {
                        const uint8_t* payload = bp2->payload;
                        on_incoming_audio_(std::make_unique<AudioStreamPacket>(AudioStreamPacket{
                            .sample_rate = server_sample_rate_,
                            .frame_duration = server_frame_duration_,
                            .timestamp = bp_ts,
                            .payload = std::vector<uint8_t>(payload, payload + bp_size)
                        }));
                    }
                } else {
                    on_incoming_audio_(std::make_unique<AudioStreamPacket>(AudioStreamPacket{
                        .sample_rate = server_sample_rate_,
                        .frame_duration = server_frame_duration_,
                        .timestamp = 0,
                        .payload = std::vector<uint8_t>((const uint8_t*)data, (const uint8_t*)data + len)
                    }));
                }
            }
        } else {
            std::string json_copy(data, len);
            auto root = cJSON_Parse(json_copy.c_str());
            if (root == nullptr) {
                ESP_LOGW(TAG, "Failed to parse JSON frame");
                return;
            }
            auto type = cJSON_GetObjectItem(root, "type");
            if (cJSON_IsString(type)) {
                if (strcmp(type->valuestring, "hello") == 0) {
                    ParseServerHello(root);
                } else if (on_incoming_json_ != nullptr) {
                    on_incoming_json_(root);
                }
            }
            cJSON_Delete(root);
        }
    });

    websocket_->OnDisconnected([this]() {
        ESP_LOGW(TAG, "Websocket disconnected");
        if (on_audio_channel_closed_ != nullptr) {
            on_audio_channel_closed_();
        }
    });

    ESP_LOGI(TAG, "Connecting to BaiZe L2 gateway: %s (protocol v%d)", url.c_str(), version_);
    if (!websocket_->Connect(url.c_str())) {
        ESP_LOGW(TAG, "Failed to connect to BaiZe L2 gateway: %s", url.c_str());
        websocket_.reset();
        return false;
    }

    last_incoming_time_ = std::chrono::steady_clock::now();
    auto message = GetHelloMessage();
    if (!SendText(message)) {
        websocket_.reset();
        return false;
    }

    EventBits_t bits = xEventGroupWaitBits(
        event_group_handle_,
        WEBSOCKET_PROTOCOL_SERVER_HELLO_EVENT,
        pdTRUE,
        pdFALSE,
        pdMS_TO_TICKS(5000)
    );
    if (!(bits & WEBSOCKET_PROTOCOL_SERVER_HELLO_EVENT)) {
        ESP_LOGW(TAG, "Timed out waiting for L2 server hello");
        websocket_.reset();
        return false;
    }

    if (on_audio_channel_opened_ != nullptr) {
        on_audio_channel_opened_();
    }

    ESP_LOGI(TAG, "BaiZe L2 WebSocket handshake completed! session_id=%s", session_id_.c_str());
    return true;
}

std::string WebsocketProtocol::GetHelloMessage() {
    cJSON* root = cJSON_CreateObject();
    cJSON_AddStringToObject(root, "type", "hello");
    cJSON_AddNumberToObject(root, "version", version_);
    cJSON_AddStringToObject(root, "transport", "websocket");

    cJSON* features = cJSON_CreateObject();
    cJSON_AddBoolToObject(features, "mcp", true);
    cJSON_AddNumberToObject(features, "baize_ext", 1);
    // Demo Round capability negotiation: L2 only pushes baize.time_sync / baize.stars_sync /
    // baize.screen_mirror_ack to boards that advertise these (zero impact on legacy clients)
    cJSON_AddNumberToObject(features, "screen_mirror", 1);
    cJSON_AddNumberToObject(features, "watch_face", 1);
    cJSON_AddItemToObject(root, "features", features);

    cJSON* audio_params = cJSON_CreateObject();
    cJSON_AddStringToObject(audio_params, "format", "opus");
    cJSON_AddNumberToObject(audio_params, "sample_rate", 16000);
    cJSON_AddNumberToObject(audio_params, "channels", 1);
    cJSON_AddNumberToObject(audio_params, "frame_duration", OPUS_FRAME_DURATION_MS);
    cJSON_AddItemToObject(root, "audio_params", audio_params);

    char* json_str = cJSON_PrintUnformatted(root);
    std::string message(json_str);
    cJSON_free(json_str);
    cJSON_Delete(root);
    return message;
}

void WebsocketProtocol::ParseServerHello(const cJSON* root) {
    auto transport = cJSON_GetObjectItem(root, "transport");
    if (transport == nullptr || !cJSON_IsString(transport) || strcmp(transport->valuestring, "websocket") != 0) {
        ESP_LOGE(TAG, "Unsupported server hello transport");
        return;
    }

    auto session_id = cJSON_GetObjectItem(root, "session_id");
    if (cJSON_IsString(session_id)) {
        session_id_ = session_id->valuestring;
        ESP_LOGI(TAG, "Received L2 Session ID: %s", session_id_.c_str());
    }

    auto audio_params = cJSON_GetObjectItem(root, "audio_params");
    if (cJSON_IsObject(audio_params)) {
        auto sample_rate = cJSON_GetObjectItem(audio_params, "sample_rate");
        if (cJSON_IsNumber(sample_rate)) {
            server_sample_rate_ = sample_rate->valueint;
        }
        auto frame_duration = cJSON_GetObjectItem(audio_params, "frame_duration");
        if (cJSON_IsNumber(frame_duration)) {
            server_frame_duration_ = frame_duration->valueint;
        }
    }

    xEventGroupSetBits(event_group_handle_, WEBSOCKET_PROTOCOL_SERVER_HELLO_EVENT);
}
