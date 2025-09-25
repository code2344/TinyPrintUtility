#!/usr/bin/env python3
"""
Temu Mini Printer GUI Controller with Image Support
Complete GUI application for controlling Temu printers from PC
"""

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext
import threading
import time
import os
from typing import Optional
from PIL import Image, ImageTk, ImageDraw, ImageFont, ImageEnhance
import io

try:
    import bluetooth
    BLUETOOTH_AVAILABLE = True
except ImportError:
    BLUETOOTH_AVAILABLE = False

try:
    import serial
    import serial.tools.list_ports
    SERIAL_AVAILABLE = True
except ImportError:
    SERIAL_AVAILABLE = False


class PrinterConnection:
    """Handles both Bluetooth and Serial connections"""
    
    def __init__(self):
        self.connection = None
        self.connection_type = None
        self.is_connected = False
        self.buffer_full = False
        self.can_write = True
        
        # Protocol constants
        self.STATUS_BUFFER_FULL = bytes.fromhex("51 78 AE 01 01 00 10 70 FF")
        self.STATUS_BUFFER_EMPTY = bytes.fromhex("51 78 AE 01 01 00 00 00 FF")
        
        # Settings
        self.mtu_size = 200
        self.send_interval = 0.01
        
    def connect_bluetooth(self, address: str) -> bool:
        """Connect via Bluetooth"""
        if not BLUETOOTH_AVAILABLE:
            raise Exception("Bluetooth not available - install pybluez")
            
        try:
            self.connection = bluetooth.BluetoothSocket(bluetooth.RFCOMM)
            self.connection.connect((address, 1))
            self.connection_type = "bluetooth"
            self.is_connected = True
            
            # Send initialization
            self._send_init_sequence()
            return True
        except Exception as e:
            raise Exception(f"Bluetooth connection failed: {e}")
    
    def connect_serial(self, port: str, baudrate: int = 9600) -> bool:
        """Connect via COM port"""
        if not SERIAL_AVAILABLE:
            raise Exception("Serial not available - install pyserial")
            
        try:
            self.connection = serial.Serial(
                port=port,
                baudrate=baudrate,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=2
            )
            self.connection_type = "serial"
            self.is_connected = True
            
            # Send initialization
            self._send_init_sequence()
            return True
        except Exception as e:
            raise Exception(f"Serial connection failed: {e}")
    
    def _send_init_sequence(self):
        """Send printer initialization sequence"""
        try:
            # ESC/POS initialization
            init_cmds = [
                b'\x1B\x40',        # ESC @ - Initialize
                b'\x1B\x33\x00',    # Set line spacing to 0
                b'\x10\x04\x01',    # Request status
            ]
            
            for cmd in init_cmds:
                self._raw_send(cmd)
                time.sleep(0.05)
        except:
            pass  # Init failure is not critical
    
    def _raw_send(self, data: bytes):
        """Send raw data"""
        if not self.is_connected or not self.connection:
            raise Exception("Not connected")
            
        if self.connection_type == "bluetooth":
            self.connection.send(data)
        elif self.connection_type == "serial":
            self.connection.write(data)
            self.connection.flush()
    
    def send_data(self, data: bytes, progress_callback=None) -> bool:
        """Send data with flow control and progress tracking"""
        try:
            total_length = len(data)
            sent_bytes = 0
            
            while sent_bytes < total_length:
                # Calculate chunk
                remaining = total_length - sent_bytes
                chunk_size = min(self.mtu_size, remaining)
                
                # Send chunk
                chunk = data[sent_bytes:sent_bytes + chunk_size]
                self._raw_send(chunk)
                sent_bytes += chunk_size
                
                # Progress callback
                if progress_callback:
                    progress = (sent_bytes / total_length) * 100
                    progress_callback(progress, sent_bytes, total_length)
                
                # Interval
                time.sleep(self.send_interval)
            
            return True
        except Exception as e:
            raise Exception(f"Send failed: {e}")
    
    def disconnect(self):
        """Disconnect from printer"""
        self.is_connected = False
        if self.connection:
            try:
                self.connection.close()
            except:
                pass
            self.connection = None
            self.connection_type = None


class ImageProcessor:
    """Handles image processing for printing"""
    
    @staticmethod
    def process_image(image_path: str, width: int = 384, dither: bool = True, 
                     contrast: float = 1.0, brightness: float = 1.0) -> bytes:
        """Process image for thermal printing"""
        with Image.open(image_path) as img:
            # Convert to grayscale
            if img.mode != 'L':
                img = img.convert('L')
            
            # Resize maintaining aspect ratio
            aspect_ratio = img.height / img.width
            height = int(width * aspect_ratio)
            img = img.resize((width, height), Image.Resampling.LANCZOS)
            
            # Apply enhancements
            if contrast != 1.0:
                enhancer = ImageEnhance.Contrast(img)
                img = enhancer.enhance(contrast)
            
            if brightness != 1.0:
                enhancer = ImageEnhance.Brightness(img)
                img = enhancer.enhance(brightness)
            
            # Convert to 1-bit
            if dither:
                img = img.convert('1')
            else:
                img = img.point(lambda x: 0 if x < 128 else 255, '1')
            
            # Convert to printer data
            return ImageProcessor._image_to_printer_data(img)
    
    @staticmethod
    def _image_to_printer_data(img: Image.Image) -> bytes:
        """Convert PIL Image to ESC/POS printer data"""
        data = bytearray()
        
        # Initialize printer
        data.extend(b'\x1B\x40')  # ESC @
        
        # Image printing command
        width_bytes = (img.width + 7) // 8
        
        # ESC/POS raster bit image command
        data.extend(b'\x1D\x76\x30\x00')  # GS v 0
        data.extend(width_bytes.to_bytes(2, 'little'))  # width in bytes
        data.extend(img.height.to_bytes(2, 'little'))   # height in pixels
        
        # Convert image data to printer format
        pixels = img.load()
        for y in range(img.height):
            for x in range(0, img.width, 8):
                byte_val = 0
                for bit in range(8):
                    if x + bit < img.width:
                        if pixels[x + bit, y] == 0:  # Black pixel
                            byte_val |= (1 << (7 - bit))
                data.append(byte_val)
        
        # Feed paper
        data.extend(b'\x1B\x64\x03')  # ESC d 3 - Feed 3 lines
        
        return bytes(data)


class PrinterGUI:
    """Main GUI application"""
    
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Temu Mini Printer Controller")
        self.root.geometry("800x700")
        self.root.resizable(True, True)
        
        # Connection
        self.printer = PrinterConnection()
        
        # GUI State
        self.current_image = None
        self.preview_image = None
        
        # Setup GUI
        self.setup_gui()
        self.update_connection_status()
        
        # Auto-scan on startup
        self.root.after(1000, self.auto_scan)
    
    def setup_gui(self):
        """Setup the GUI layout"""
        # Main notebook
        notebook = ttk.Notebook(self.root)
        notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # Connection tab
        self.setup_connection_tab(notebook)
        
        # Text printing tab  
        self.setup_text_tab(notebook)
        
        # Image printing tab
        self.setup_image_tab(notebook)
        
        # Settings tab
        self.setup_settings_tab(notebook)
        
        # Status bar
        self.status_var = tk.StringVar()
        self.status_var.set("Ready - Not Connected")
        status_bar = ttk.Label(self.root, textvariable=self.status_var, relief=tk.SUNKEN)
        status_bar.pack(side=tk.BOTTOM, fill=tk.X)
    
    def setup_connection_tab(self, notebook):
        """Setup connection tab"""
        conn_frame = ttk.Frame(notebook)
        notebook.add(conn_frame, text="Connection")
        
        # Connection type
        ttk.Label(conn_frame, text="Connection Type:").pack(pady=5)
        self.conn_type_var = tk.StringVar(value="bluetooth")
        
        type_frame = ttk.Frame(conn_frame)
        type_frame.pack(pady=5)
        ttk.Radiobutton(type_frame, text="Bluetooth", variable=self.conn_type_var, 
                       value="bluetooth", command=self.on_connection_type_change).pack(side=tk.LEFT, padx=10)
        ttk.Radiobutton(type_frame, text="COM Port", variable=self.conn_type_var, 
                       value="serial", command=self.on_connection_type_change).pack(side=tk.LEFT, padx=10)
        
        # Device selection
        ttk.Label(conn_frame, text="Available Devices:").pack(pady=(20,5))
        
        # Device listbox
        list_frame = ttk.Frame(conn_frame)
        list_frame.pack(fill=tk.BOTH, expand=True, padx=20, pady=5)
        
        self.device_listbox = tk.Listbox(list_frame, height=8)
        scrollbar = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=self.device_listbox.yview)
        self.device_listbox.configure(yscrollcommand=scrollbar.set)
        
        self.device_listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        
        # Buttons
        button_frame = ttk.Frame(conn_frame)
        button_frame.pack(pady=10)
        
        self.scan_btn = ttk.Button(button_frame, text="Scan Devices", command=self.scan_devices)
        self.scan_btn.pack(side=tk.LEFT, padx=5)
        
        self.connect_btn = ttk.Button(button_frame, text="Connect", command=self.connect_device)
        self.connect_btn.pack(side=tk.LEFT, padx=5)
        
        self.disconnect_btn = ttk.Button(button_frame, text="Disconnect", command=self.disconnect_device)
        self.disconnect_btn.pack(side=tk.LEFT, padx=5)
        
        # Connection status
        self.conn_status_var = tk.StringVar()
        self.conn_status_var.set("Not Connected")
        ttk.Label(conn_frame, textvariable=self.conn_status_var, font=("Arial", 10, "bold")).pack(pady=10)
    
    def setup_text_tab(self, notebook):
        """Setup text printing tab"""
        text_frame = ttk.Frame(notebook)
        notebook.add(text_frame, text="Text Printing")
        
        # Text input
        ttk.Label(text_frame, text="Text to Print:").pack(pady=5)
        
        self.text_input = scrolledtext.ScrolledText(text_frame, height=10, width=60)
        self.text_input.pack(padx=20, pady=10, fill=tk.BOTH, expand=True)
        
        # Formatting options
        format_frame = ttk.LabelFrame(text_frame, text="Formatting")
        format_frame.pack(padx=20, pady=10, fill=tk.X)
        
        self.bold_var = tk.BooleanVar()
        self.center_var = tk.BooleanVar()
        self.large_var = tk.BooleanVar()
        
        ttk.Checkbutton(format_frame, text="Bold", variable=self.bold_var).pack(side=tk.LEFT, padx=10)
        ttk.Checkbutton(format_frame, text="Center", variable=self.center_var).pack(side=tk.LEFT, padx=10)
        ttk.Checkbutton(format_frame, text="Large", variable=self.large_var).pack(side=tk.LEFT, padx=10)
        
        # Print button
        ttk.Button(text_frame, text="Print Text", command=self.print_text, 
                  style="Accent.TButton").pack(pady=20)
    
    def setup_image_tab(self, notebook):
        """Setup image printing tab"""
        image_frame = ttk.Frame(notebook)
        notebook.add(image_frame, text="Image Printing")
        
        # File selection
        file_frame = ttk.Frame(image_frame)
        file_frame.pack(pady=10, fill=tk.X, padx=20)
        
        ttk.Label(file_frame, text="Image File:").pack(side=tk.LEFT)
        self.image_path_var = tk.StringVar()
        ttk.Entry(file_frame, textvariable=self.image_path_var, width=50).pack(side=tk.LEFT, padx=10, fill=tk.X, expand=True)
        ttk.Button(file_frame, text="Browse", command=self.browse_image).pack(side=tk.RIGHT)
        
        # Preview and settings
        content_frame = ttk.Frame(image_frame)
        content_frame.pack(fill=tk.BOTH, expand=True, padx=20, pady=10)
        
        # Preview
        preview_frame = ttk.LabelFrame(content_frame, text="Preview")
        preview_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 10))
        
        self.preview_label = ttk.Label(preview_frame, text="No image selected", anchor=tk.CENTER)
        self.preview_label.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # Settings
        settings_frame = ttk.LabelFrame(content_frame, text="Image Settings")
        settings_frame.pack(side=tk.RIGHT, fill=tk.Y, padx=(10, 0))
        
        # Width
        ttk.Label(settings_frame, text="Width (pixels):").pack(pady=5)
        self.width_var = tk.IntVar(value=384)
        width_spin = ttk.Spinbox(settings_frame, from_=100, to=800, textvariable=self.width_var, width=10)
        width_spin.pack(pady=5)
        
        # Contrast
        ttk.Label(settings_frame, text="Contrast:").pack(pady=(20,5))
        self.contrast_var = tk.DoubleVar(value=1.0)
        contrast_scale = ttk.Scale(settings_frame, from_=0.5, to=2.0, variable=self.contrast_var, orient=tk.HORIZONTAL)
        contrast_scale.pack(pady=5, fill=tk.X)
        ttk.Label(settings_frame, textvariable=self.contrast_var).pack()
        
        # Brightness
        ttk.Label(settings_frame, text="Brightness:").pack(pady=(20,5))
        self.brightness_var = tk.DoubleVar(value=1.0)
        brightness_scale = ttk.Scale(settings_frame, from_=0.5, to=2.0, variable=self.brightness_var, orient=tk.HORIZONTAL)
        brightness_scale.pack(pady=5, fill=tk.X)
        ttk.Label(settings_frame, textvariable=self.brightness_var).pack()
        
        # Dithering
        self.dither_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(settings_frame, text="Use Dithering", variable=self.dither_var).pack(pady=20)
        
        # Buttons
        btn_frame = ttk.Frame(settings_frame)
        btn_frame.pack(pady=20, fill=tk.X)
        
        ttk.Button(btn_frame, text="Preview", command=self.preview_image).pack(pady=5, fill=tk.X)
        ttk.Button(btn_frame, text="Print Image", command=self.print_image, 
                  style="Accent.TButton").pack(pady=5, fill=tk.X)
        
        # Progress bar
        self.progress_var = tk.DoubleVar()
        self.progress_bar = ttk.Progressbar(image_frame, variable=self.progress_var, maximum=100)
        self.progress_bar.pack(fill=tk.X, padx=20, pady=10)
    
    def setup_settings_tab(self, notebook):
        """Setup settings tab"""
        settings_frame = ttk.Frame(notebook)
        notebook.add(settings_frame, text="Settings")
        
        # Connection settings
        conn_settings = ttk.LabelFrame(settings_frame, text="Connection Settings")
        conn_settings.pack(fill=tk.X, padx=20, pady=10)
        
        ttk.Label(conn_settings, text="MTU Size (bytes):").pack(pady=5)
        self.mtu_var = tk.IntVar(value=200)
        ttk.Spinbox(conn_settings, from_=50, to=1000, textvariable=self.mtu_var, width=10).pack(pady=5)
        
        ttk.Label(conn_settings, text="Send Interval (ms):").pack(pady=5)
        self.interval_var = tk.IntVar(value=10)
        ttk.Spinbox(conn_settings, from_=1, to=100, textvariable=self.interval_var, width=10).pack(pady=5)
        
        # Apply button
        ttk.Button(conn_settings, text="Apply Settings", command=self.apply_settings).pack(pady=10)
        
        # Test functions
        test_frame = ttk.LabelFrame(settings_frame, text="Test Functions")
        test_frame.pack(fill=tk.X, padx=20, pady=10)
        
        ttk.Button(test_frame, text="Print Test Page", command=self.print_test_page).pack(pady=5)
        ttk.Button(test_frame, text="Feed Paper", command=self.feed_paper).pack(pady=5)
        
        # About
        about_frame = ttk.LabelFrame(settings_frame, text="About")
        about_frame.pack(fill=tk.X, padx=20, pady=10)
        
        about_text = """Temu Mini Printer Controller
Version 1.0

Supports both Bluetooth and COM port connections.
Compatible with ESC/POS thermal printers.

Requirements:
- pybluez (for Bluetooth)
- pyserial (for COM ports)
- PIL/Pillow (for image processing)"""
        
        ttk.Label(about_frame, text=about_text, justify=tk.LEFT).pack(padx=10, pady=10)
    
    def on_connection_type_change(self):
        """Handle connection type change"""
        self.device_listbox.delete(0, tk.END)
        self.scan_devices()
    
    def auto_scan(self):
        """Automatically scan for devices on startup"""
        try:
            self.scan_devices()
        except:
            pass
    
    def scan_devices(self):
        """Scan for devices based on connection type"""
        def scan_thread():
            try:
                self.scan_btn.config(state="disabled", text="Scanning...")
                self.device_listbox.delete(0, tk.END)
                
                if self.conn_type_var.get() == "bluetooth":
                    if not BLUETOOTH_AVAILABLE:
                        self.device_listbox.insert(tk.END, "Bluetooth not available - install pybluez")
                        return
                    
                    devices = bluetooth.discover_devices(duration=8, lookup_names=True)
                    for addr, name in devices:
                        self.device_listbox.insert(tk.END, f"{name or 'Unknown'} - {addr}")
                        
                else:  # serial
                    if not SERIAL_AVAILABLE:
                        self.device_listbox.insert(tk.END, "Serial not available - install pyserial")
                        return
                        
                    ports = serial.tools.list_ports.comports()
                    for port in ports:
                        description = port.description or "Unknown device"
                        self.device_listbox.insert(tk.END, f"{port.device} - {description}")
                
                if self.device_listbox.size() == 0:
                    self.device_listbox.insert(tk.END, "No devices found")
                    
            except Exception as e:
                messagebox.showerror("Scan Error", str(e))
            finally:
                self.scan_btn.config(state="normal", text="Scan Devices")
        
        threading.Thread(target=scan_thread, daemon=True).start()
    
    def connect_device(self):
        """Connect to selected device"""
        selection = self.device_listbox.curselection()
        if not selection:
            messagebox.showwarning("No Selection", "Please select a device to connect to")
            return
        
        device_text = self.device_listbox.get(selection[0])
        
        def connect_thread():
            try:
                self.connect_btn.config(state="disabled", text="Connecting...")
                
                if self.conn_type_var.get() == "bluetooth":
                    # Extract MAC address
                    address = device_text.split(" - ")[-1]
                    self.printer.connect_bluetooth(address)
                    
                else:  # serial
                    # Extract COM port
                    port = device_text.split(" - ")[0]
                    self.printer.connect_serial(port)
                
                # Update UI
                self.root.after(0, self.update_connection_status)
                self.root.after(0, lambda: messagebox.showinfo("Success", "Connected to printer!"))
                
            except Exception as e:
                self.root.after(0, lambda: messagebox.showerror("Connection Error", str(e)))
            finally:
                self.connect_btn.config(state="normal", text="Connect")
        
        threading.Thread(target=connect_thread, daemon=True).start()
    
    def disconnect_device(self):
        """Disconnect from printer"""
        self.printer.disconnect()
        self.update_connection_status()
        messagebox.showinfo("Disconnected", "Disconnected from printer")
    
    def update_connection_status(self):
        """Update connection status display"""
        if self.printer.is_connected:
            self.conn_status_var.set(f"Connected ({self.printer.connection_type})")
            self.status_var.set(f"Connected via {self.printer.connection_type}")
        else:
            self.conn_status_var.set("Not Connected")
            self.status_var.set("Ready - Not Connected")
    
    def print_text(self):
        """Print text with formatting"""
        if not self.printer.is_connected:
            messagebox.showerror("Not Connected", "Please connect to printer first")
            return
        
        text = self.text_input.get("1.0", tk.END).strip()
        if not text:
            messagebox.showwarning("No Text", "Please enter text to print")
            return
        
        def print_thread():
            try:
                # Create formatted data
                data = bytearray()
                
                # Initialize
                data.extend(b'\x1B\x40')  # ESC @
                
                # Apply formatting
                if self.bold_var.get():
                    data.extend(b'\x1B\x45\x01')  # Bold on
                if self.center_var.get():
                    data.extend(b'\x1B\x61\x01')  # Center align
                if self.large_var.get():
                    data.extend(b'\x1D\x21\x11')  # Double size
                
                # Add text
                data.extend(text.encode('utf-8', errors='ignore'))
                data.extend(b'\n')
                
                # Reset formatting
                if self.bold_var.get():
                    data.extend(b'\x1B\x45\x00')  # Bold off
                if self.center_var.get():
                    data.extend(b'\x1B\x61\x00')  # Left align
                if self.large_var.get():
                    data.extend(b'\x1D\x21\x00')  # Normal size
                
                # Feed
                data.extend(b'\n\n')
                
                # Send data
                self.printer.send_data(bytes(data))
                
                self.root.after(0, lambda: messagebox.showinfo("Success", "Text printed successfully!"))
                
            except Exception as e:
                self.root.after(0, lambda: messagebox.showerror("Print Error", str(e)))
        
        threading.Thread(target=print_thread, daemon=True).start()
    
    def browse_image(self):
        """Browse for image file"""
        filename = filedialog.askopenfilename(
            title="Select Image",
            filetypes=[
                ("Image files", "*.png *.jpg *.jpeg *.gif *.bmp *.tiff"),
                ("All files", "*.*")
            ]
        )
        if filename:
            self.image_path_var.set(filename)
            self.preview_image()
    
    def preview_image(self):
        """Preview processed image"""
        image_path = self.image_path_var.get()
        if not image_path or not os.path.exists(image_path):
            messagebox.showerror("File Error", "Please select a valid image file")
            return
        
        try:
            # Process image for preview
            with Image.open(image_path) as img:
                # Convert to grayscale and resize for preview
                if img.mode != 'L':
                    img = img.convert('L')
                
                # Resize to fit preview (maintain aspect ratio)
                preview_width = 300
                aspect_ratio = img.height / img.width
                preview_height = int(preview_width * aspect_ratio)
                
                if preview_height > 400:
                    preview_height = 400
                    preview_width = int(preview_height / aspect_ratio)
                
                img_preview = img.resize((preview_width, preview_height), Image.Resampling.LANCZOS)
                
                # Apply enhancements
                from PIL import ImageEnhance
                if self.contrast_var.get() != 1.0:
                    enhancer = ImageEnhance.Contrast(img_preview)
                    img_preview = enhancer.enhance(self.contrast_var.get())
                
                if self.brightness_var.get() != 1.0:
                    enhancer = ImageEnhance.Brightness(img_preview)
                    img_preview = enhancer.enhance(self.brightness_var.get())
                
                # Convert to 1-bit for preview
                if self.dither_var.get():
                    img_preview = img_preview.convert('1')
                else:
                    img_preview = img_preview.point(lambda x: 0 if x < 128 else 255, '1')
                
                # Convert to PhotoImage
                photo = ImageTk.PhotoImage(img_preview)
                self.preview_label.configure(image=photo, text="")
                self.preview_label.image = photo  # Keep reference
                
        except Exception as e:
            messagebox.showerror("Preview Error", f"Cannot preview image: {e}")
    
    def print_image(self):
        """Print image"""
        if not self.printer.is_connected:
            messagebox.showerror("Not Connected", "Please connect to printer first")
            return
        
        image_path = self.image_path_var.get()
        if not image_path or not os.path.exists(image_path):
            messagebox.showerror("File Error", "Please select a valid image file")
            return
        
        def print_thread():
            try:
                self.progress_var.set(0)
                
                # Process image
                self.root.after(0, lambda: self.status_var.set("Processing image..."))
                
                printer_data = ImageProcessor.process_image(
                    image_path,
                    width=self.width_var.get(),
                    dither=self.dither_var.get(),
                    contrast=self.contrast_var.get(),
                    brightness=self.brightness_var.get()
                )
                
                self.root.after(0, lambda: self.status_var.set("Sending to printer..."))
                
                # Send with progress tracking
                def progress_callback(progress, sent, total):
                    self.root.after(0, lambda: self.progress_var.set(progress))
                    self.root.after(0, lambda: self.status_var.set(f"Printing... {sent}/{total} bytes"))
                
                self.printer.send_data(printer_data, progress_callback)
                
                self.root.after(0, lambda: self.progress_var.set(100))
                self.root.after(0, lambda: self.status_var.set("Print completed!"))
                self.root.after(0, lambda: messagebox.showinfo("Success", "Image printed successfully!"))
                
                # Reset progress after delay
                self.root.after(3000, lambda: self.progress_var.set(0))
                
            except Exception as e:
                self.root.after(0, lambda: messagebox.showerror("Print Error", str(e)))
                self.root.after(0, lambda: self.status_var.set("Print failed"))
        
        threading.Thread(target=print_thread, daemon=True).start()
    
    def apply_settings(self):
        """Apply connection settings"""
        self.printer.mtu_size = self.mtu_var.get()
        self.printer.send_interval = self.interval_var.get() / 1000.0  # Convert ms to seconds
        messagebox.showinfo("Settings Applied", "Connection settings have been updated")
    
    def print_test_page(self):
        """Print test page"""
        if not self.printer.is_connected:
            messagebox.showerror("Not Connected", "Please connect to printer first")
            return
        
        def test_thread():
            try:
                test_data = bytearray()
                
                # Initialize
                test_data.extend(b'\x1B\x40')  # ESC @
                
                # Test content
                test_data.extend(b'=== PRINTER TEST PAGE ===\n')
                test_data.extend(b'Temu Mini Printer Controller\n')
                test_data.extend(f'Time: {time.strftime("%Y-%m-%d %H:%M:%S")}\n'.encode())
                test_data.extend(f'Connection: {self.printer.connection_type}\n'.encode())
                test_data.extend(f'MTU Size: {self.printer.mtu_size} bytes\n'.encode())
                test_data.extend(b'\n')
                
                # Character test
                test_data.extend(b'Character Test:\n')
                test_data.extend(b'ABCDEFGHIJKLMNOPQRSTUVWXYZ\n')
                test_data.extend(b'abcdefghijklmnopqrstuvwxyz\n')
                test_data.extend(b'0123456789 !@#$%^&*()_+-=\n')
                test_data.extend(b'\n')
                
                # Formatting test
                test_data.extend(b'\x1B\x45\x01')  # Bold on
                test_data.extend(b'Bold Text\n')
                test_data.extend(b'\x1B\x45\x00')  # Bold off
                
                test_data.extend(b'\x1B\x61\x01')  # Center
                test_data.extend(b'Centered Text\n')
                test_data.extend(b'\x1B\x61\x00')  # Left align
                
                test_data.extend(b'\x1D\x21\x11')  # Double size
                test_data.extend(b'Large Text\n')
                test_data.extend(b'\x1D\x21\x00')  # Normal size
                
                # Line patterns
                test_data.extend(b'\n')
                test_data.extend(b'Pattern Tests:\n')
                test_data.extend(b'-' * 32 + b'\n')
                test_data.extend(b'*' * 32 + b'\n')
                test_data.extend(b'=' * 32 + b'\n')
                
                # Feed paper
                test_data.extend(b'\n\n=== END TEST PAGE ===\n\n\n')
                
                self.printer.send_data(bytes(test_data))
                
                self.root.after(0, lambda: messagebox.showinfo("Success", "Test page printed!"))
                
            except Exception as e:
                self.root.after(0, lambda: messagebox.showerror("Test Error", str(e)))
        
        threading.Thread(target=test_thread, daemon=True).start()
    
    def feed_paper(self):
        """Feed paper"""
        if not self.printer.is_connected:
            messagebox.showerror("Not Connected", "Please connect to printer first")
            return
        
        try:
            # Feed 5 lines
            feed_data = b'\x1B\x64\x05'  # ESC d 5
            self.printer.send_data(feed_data)
            messagebox.showinfo("Success", "Paper fed")
        except Exception as e:
            messagebox.showerror("Feed Error", str(e))
    
    def run(self):
        """Run the GUI application"""
        try:
            # Set application icon if available
            # self.root.iconbitmap('printer_icon.ico')
            pass
        except:
            pass
        
        # Handle window closing
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)
        
        # Run main loop
        self.root.mainloop()
    
    def on_closing(self):
        """Handle application closing"""
        if self.printer.is_connected:
            self.printer.disconnect()
        self.root.destroy()


def main():
    """Main entry point"""
    
    # Check dependencies
    missing_deps = []
    if not BLUETOOTH_AVAILABLE:
        missing_deps.append("pybluez (for Bluetooth support)")
    if not SERIAL_AVAILABLE:
        missing_deps.append("pyserial (for COM port support)")
    
    try:
        import PIL
    except ImportError:
        missing_deps.append("Pillow (for image support)")
    
    if missing_deps:
        print("Missing dependencies:")
        for dep in missing_deps:
            print(f"  - {dep}")
        print("\nInstall with:")
        print("pip install pybluez pyserial pillow")
        
        # Ask if user wants to continue anyway
        root = tk.Tk()
        root.withdraw()  # Hide main window
        
        result = messagebox.askyesno(
            "Missing Dependencies",
            f"Some dependencies are missing:\n\n" + "\n".join([f"• {dep}" for dep in missing_deps]) +
            f"\n\nSome features may not work. Continue anyway?"
        )
        
        root.destroy()
        
        if not result:
            return
    
    # Create and run GUI
    app = PrinterGUI()
    app.run()


if __name__ == "__main__":
    main()
