package com.example;

public class Hello {
    public void run() {
        greet();
        System.out.println("x");
    }

    public void greet() {
        run();
    }
}
